# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro v3.0 — ModernGL OpenGL GPU Shader 渲染合成引擎。
將背景運鏡縮放、低音重拍震動、背景壓暗、四周暗角、底部護眼暗幕、副歌閃光與透明覆蓋層合成
全部移至 GPU Fragment Shader 單次 Pass 執行（RTX 3070 Ti 等獨顯大幅減輕 CPU 逐幀負擔）。
若本機環境未安裝 moderngl 或無可用 OpenGL 環境，自動靜默退回 Pillow CPU 管線。
"""

import math
from typing import Optional, Tuple

import numpy as np
from PIL import Image

from core.logging_utils import get_logger

logger = get_logger("gpu_compositor")

_VERT_SRC = """
#version 330
in vec2 in_pos;
in vec2 in_uv;
out vec2 v_uv;
void main() {
    gl_Position = vec4(in_pos, 0.0, 1.0);
    v_uv = in_uv;
}
"""

_FRAG_SRC = """
#version 330
uniform sampler2D u_bg;
uniform sampler2D u_ov;
uniform vec2 u_uv_scale;
uniform vec2 u_uv_offset;
uniform float u_dim_factor;
uniform float u_vignette;
uniform float u_scrim;
uniform vec3 u_flash_rgb;
uniform float u_flash_alpha;
uniform float u_fade_mul;
in vec2 v_uv;
out vec4 f_color;

void main() {
    vec2 bg_uv = clamp(v_uv * u_uv_scale + u_uv_offset, vec2(0.001), vec2(0.999));
    vec3 col = texture(u_bg, bg_uv).rgb * u_dim_factor;

    if (u_vignette > 0.5) {
        vec2 d = (v_uv - vec2(0.5)) * 2.0;
        float dist = length(d);
        float vig = smoothstep(0.65, 1.48, dist);
        col *= (1.0 - vig * 0.42);
    }

    if (u_scrim > 0.5) {
        float sc = smoothstep(0.52, 0.98, v_uv.y);
        col *= (1.0 - sc * 0.52);
    }

    if (u_flash_alpha > 0.001) {
        col = mix(col, u_flash_rgb, u_flash_alpha);
    }

    vec4 ov = texture(u_ov, v_uv);
    vec3 out_rgb = mix(col, ov.rgb, ov.a) * u_fade_mul;
    f_color = vec4(clamp(out_rgb, 0.0, 1.0), 1.0);
}
"""


def is_gpu_shader_available() -> bool:
    try:
        import moderngl  # noqa: F401
        return True
    except Exception:
        return False


class GpuFrameCompositor:
    """基於 ModernGL 的單次 Pass GPU 畫面合成器，供 render_mv_video 單／多處理序加速使用。"""

    def __init__(self, width: int, height: int):
        import moderngl

        self.W = int(width)
        self.H = int(height)
        self.ctx = moderngl.create_standalone_context()
        self.renderer_name = str(self.ctx.info.get("GL_RENDERER") or "OpenGL GPU")
        self.prog = self.ctx.program(vertex_shader=_VERT_SRC, fragment_shader=_FRAG_SRC)

        # 全螢幕四邊形（v_uv.y=0 對應影像頂部，與 PIL 座標系一致）
        quad = np.array([
            -1.0,  1.0, 0.0, 0.0,
             1.0,  1.0, 1.0, 0.0,
            -1.0, -1.0, 0.0, 1.0,
             1.0, -1.0, 1.0, 1.0,
        ], dtype="f4")
        self.vbo = self.ctx.buffer(quad.tobytes())
        self.vao = self.ctx.simple_vertex_array(self.prog, self.vbo, "in_pos", "in_uv")

        self.fbo_tex = self.ctx.texture((self.W, self.H), 3)
        self.fbo = self.ctx.framebuffer(color_attachments=[self.fbo_tex])

        self._bg_tex = None
        self._bg_key = None
        self._ov_tex = self.ctx.texture((self.W, self.H), 4)
        self._ov_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        self._released = False

    def set_background_image(self, bg_rgb: Image.Image, key: object = None) -> None:
        if key is not None and self._bg_key == key and self._bg_tex is not None:
            return
        if bg_rgb.mode != "RGB":
            bg_rgb = bg_rgb.convert("RGB")
        bw, bh = bg_rgb.size
        raw = bg_rgb.tobytes()
        if self._bg_tex is None or self._bg_tex.size != (bw, bh):
            if self._bg_tex is not None:
                self._bg_tex.release()
            import moderngl
            self._bg_tex = self.ctx.texture((bw, bh), 3, raw)
            self._bg_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        else:
            self._bg_tex.write(raw)
        self._bg_key = key

    def compose_frame(
        self,
        overlay_rgba: Image.Image,
        *,
        zoom: float = 1.0,
        pan_x_norm: float = 0.0,
        pan_y_norm: float = 0.0,
        bg_dim_pct: int = 0,
        enable_vignette: bool = False,
        enable_scrim: bool = False,
        flash_rgb: Tuple[int, int, int] = (255, 255, 255),
        flash_alpha: float = 0.0,
        fade_mul: float = 1.0,
    ) -> np.ndarray:
        if self._bg_tex is None:
            raise RuntimeError("GPU compositor background texture not initialized.")
        if overlay_rgba.mode != "RGBA":
            overlay_rgba = overlay_rgba.convert("RGBA")
        if overlay_rgba.size != (self.W, self.H):
            overlay_rgba = overlay_rgba.resize((self.W, self.H), Image.BILINEAR)

        self._ov_tex.write(overlay_rgba.tobytes())

        z = max(1.0, float(zoom))
        uv_s = 1.0 / z
        margin = (1.0 - uv_s) * 0.5
        ox = margin + max(-margin, min(margin, float(pan_x_norm) * margin))
        oy = margin + max(-margin, min(margin, float(pan_y_norm) * margin))

        self.fbo.use()
        self.ctx.viewport = (0, 0, self.W, self.H)
        self._bg_tex.use(location=0)
        self._ov_tex.use(location=1)

        self.prog["u_bg"].value = 0
        self.prog["u_ov"].value = 1
        self.prog["u_uv_scale"].value = (uv_s, uv_s)
        self.prog["u_uv_offset"].value = (ox, oy)
        self.prog["u_dim_factor"].value = max(0.15, 1.0 - max(0, min(80, int(bg_dim_pct))) / 100.0)
        self.prog["u_vignette"].value = 1.0 if enable_vignette else 0.0
        self.prog["u_scrim"].value = 1.0 if enable_scrim else 0.0
        self.prog["u_flash_rgb"].value = (flash_rgb[0] / 255.0, flash_rgb[1] / 255.0, flash_rgb[2] / 255.0)
        self.prog["u_flash_alpha"].value = max(0.0, min(0.85, float(flash_alpha)))
        self.prog["u_fade_mul"].value = max(0.0, min(1.0, float(fade_mul)))

        import moderngl
        self.vao.render(moderngl.TRIANGLE_STRIP)
        raw = self.fbo.read(components=3, alignment=1)
        # OpenGL framebuffer 原點在左下，垂直翻轉回 top-down RGB (H, W, 3)
        arr = np.frombuffer(raw, dtype=np.uint8).reshape((self.H, self.W, 3))
        return np.ascontiguousarray(arr[::-1, :, :])

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        for obj in (self._bg_tex, self._ov_tex, self.fbo, self.fbo_tex, self.vao, self.vbo, self.prog, self.ctx):
            if obj is not None:
                try:
                    obj.release()
                except Exception:
                    pass


def create_gpu_compositor(width: int, height: int) -> Optional[GpuFrameCompositor]:
    """嘗試建立 GPU 合成器；若環境不支援 OpenGL 3.3 或未裝 moderngl 則回傳 None。"""
    if not is_gpu_shader_available():
        return None
    try:
        comp = GpuFrameCompositor(width, height)
        logger.info("已啟用 GPU Shader 合成加速：%s (%dx%d)", comp.renderer_name, width, height)
        return comp
    except Exception:
        logger.warning("GPU Shader 合成器初始化失敗，自動退回 Pillow CPU 合成", exc_info=True)
        return None


def compute_motion_uv_params(
    t: float,
    motion_style: str,
    bass_energy: float = 0.0,
    beat_pulse: float = 0.0,
    is_chorus: bool = False,
) -> Tuple[float, float, float]:
    """計算靜態背景在 GPU Shader 中的 (zoom, pan_x_norm, pan_y_norm) 參數。"""
    if motion_style == "static":
        return 1.0, 0.0, 0.0
    if motion_style == "beat_pulse":
        z = 1.04 + 0.045 * max(0.0, min(1.0, beat_pulse)) + (0.02 if is_chorus else 0.0)
        px = math.sin(t * 0.55) * 0.35
        py = math.cos(t * 0.43) * 0.35
        return z, px, py
    if motion_style == "cinema_pan":
        z = 1.10 + 0.02 * math.sin(t * 0.35)
        px = math.sin(t * 0.32) * 0.85
        py = math.cos(t * 0.24) * 0.40
        return z, px, py
    # breathe / stardust
    z = 1.05 + 0.035 * math.sin(t * 0.55) + 0.015 * max(0.0, min(1.0, beat_pulse))
    px = math.sin(t * 0.36) * 0.45
    py = math.cos(t * 0.28) * 0.35
    return z, px, py
