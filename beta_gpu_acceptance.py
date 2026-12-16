"""Offline GPU lifecycle test. No CPU fallback or billable services."""
import gc
from pathlib import Path
import psutil
from PIL import Image
from core.gpu_compositor import GpuFrameCompositor


def exercise(cycles=16, frames=24):
    proc = psutil.Process()
    image = Image.new("RGB", (1920, 1080), (10, 80, 180))
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    overlay.paste((255, 20, 20, 255), (900, 500, 1020, 580))
    samples = []
    for step in range(cycles):
        compositor = GpuFrameCompositor(*image.size)
        try:
            if step == 0:
                print(compositor.renderer_name, flush=True)
            compositor.set_background_image(image, key=step)
            for frame in range(frames):
                pixels = compositor.compose_frame(
                    overlay, zoom=1 + frame / 1000, pan_x_norm=0, pan_y_norm=0,
                    bg_dim_pct=0, enable_vignette=True, enable_scrim=True,
                    flash_rgb=(255, 255, 255), flash_alpha=0.1, fade_mul=1.0,
                )
                assert pixels.shape == (1080, 1920, 3)
                assert pixels[540, 960, 0] > 200
                del pixels
        finally:
            compositor.release()
            compositor.release()
        del compositor
        gc.collect()
        sample = (step + 1, proc.memory_info().rss // 1048576, proc.num_handles())
        samples.append(sample)
        print(*sample, flush=True)
    return samples


if __name__ == "__main__":
    exercise()
