# -*- coding: utf-8 -*-
import os
from copy import deepcopy
from typing import List, Optional, Set, Tuple

from PyQt6.QtWidgets import QMessageBox

try:
    import lyrics_aligner
    HAS_ALIGNER = True
except Exception:
    lyrics_aligner = None
    HAS_ALIGNER = False

from core.logging_utils import get_logger

logger = get_logger('studio.align')


class AlignMixin:
    """AI 強制對齊、漏詞掃描、雙色審核與 Gemini 雲端助理模組。"""

    def start_ai_align_thread(self):
        if not HAS_ALIGNER:
            QMessageBox.critical(self, "模組缺少", "找不到 lyrics_aligner.py 或未安裝 stable-ts。")
            return
        if self.is_aligning or self.is_rendering:
            return
        a_path = self.ent_audio.text().strip()
        raw_lyrics = self.txt_lyrics.toPlainText().strip()
        if not a_path or not os.path.exists(a_path):
            QMessageBox.critical(self, "素材缺少", "請先在左上角選擇音樂檔！")
            return
        if not raw_lyrics:
            QMessageBox.information(self, "歌詞空白", "請先貼上歌詞。若要全曲聽寫，請另按「AI 補漏詞」。")
            return

        self._source_anchors = []
        if self.keep_srt.isChecked():
            cache = self.aligned_lines_cache
            if cache and all(line.get("srt_anchor") for line in cache):
                if lyrics_aligner.format_for_app(cache).strip() != raw_lyrics:
                    QMessageBox.information(self, "字幕時間已變動", "請重新匯入 SRT，或關閉保留字幕時間再對齊。")
                    return
                self._source_anchors = [(line["start"], line["end"], line["text"]) for line in cache]
                raw_lyrics = "\n".join(t for _, _, t in self._source_anchors)
        self.stop_preview_playback()
        model_size = self.cb_align_model.currentText().split()[0].strip()
        lang_raw = self.cb_align_lang.currentText().strip()
        language = "auto" if lang_raw == "自動偵測" else lang_raw.split()[0].strip()
        only_voice_freq = self.sw_voice_filter.isChecked()
        vocal_sep = self.sw_vocal_sep.isChecked()

        self.cancel_align_event.clear()
        self.is_aligning = True
        self._set_busy(True)
        self.progress_bar.setValue(0)
        self._set_status("準備啟動 AI 強制對齊引擎（可隨時點「⏹ 取消」）...", "#F59E0B")

        self._start_bg_thread(
            target=self._run_ai_align,
            args=(a_path, raw_lyrics, language, model_size, only_voice_freq, vocal_sep),
        )

    def _run_ai_align(self, audio_path, raw_lyrics, language, model_size, only_voice_freq, vocal_sep):
        def _on_prog(pct, msg):
            self._signals.progress.emit(float(pct), msg, "#F59E0B" if pct < 100 else "#34D399")

        try:
            res = lyrics_aligner.align_lyrics(
                media_path=audio_path,
                raw_lyrics=raw_lyrics,
                language=language,
                model_size=model_size,
                only_voice_freq=only_voice_freq,
                vocal_separation=vocal_sep,
                detect_missing=False,
                cancel_event=self.cancel_align_event,
                progress_callback=_on_prog,
            )
            self._signals.alignDone.emit(res)
        except InterruptedError:
            self._signals.alignCancelled.emit()
        except Exception as e:
            logger.exception("AI 強制對齊執行緒發生錯誤")
            self._signals.alignError.emit(str(e))
        finally:
            self._signals.workerFinished.emit("align")

    def _on_align_done(self, res: dict):
        anchors = getattr(self, "_source_anchors", [])
        self._source_anchors = []
        if anchors:
            try:
                res = lyrics_aligner.anchor_subtitles(res, anchors)
            except ValueError:
                self._on_align_error("字幕行數或文字不符，已保留原始字幕。")
                return
        self._push_undo_snapshot("歌詞對齊")
        aligned_lines = res["lines"]
        formatted_text = lyrics_aligner.format_for_app(aligned_lines)
        self.aligned_lines_cache = aligned_lines
        self.txt_lyrics.setPlainText(formatted_text)
        self.progress_bar.setValue(1000)
        unmatched = res.get("unmatched_indices") or []
        supplemented = res.get("supplemented_indices") or []
        recovered = bool(res.get("recovered"))
        self._apply_unmatched_marks(unmatched)
        self._apply_supplemented_marks(supplemented)

        detail_blocks = [
            f"✨ 完成歌詞處理共 {len(aligned_lines)} 句（語言：{res['language']}，模型：{res['model']}）！"
        ]
        if not anchors and res.get("onset_review_indices"):
            nums = "、".join(map(str, res["onset_review_indices"]))
            detail_blocks.append(f"第 {nums} 行的人聲起唱點不明確，已保留模型時間，建議試聽。")
        if supplemented:
            s_nums = "、".join(str(n) for n in supplemented[:8])
            if len(supplemented) > 8:
                s_nums += f" 等共 {len(supplemented)} 句"
            detail_blocks.append(
                f"🟦 【AI 自動補詞 {len(supplemented)} 句】第 {s_nums} 行已在歌詞框與時間軸以「青綠色」標註：\n"
                f"  • 點上方「⬇ 下個」或雙擊該行即可直接試聽原音\n"
                f"  • 正確要留 → 點「✔ 保留」或「✔ 全留」\n"
                f"  • 誤辨／雜音 → 點「🗑 刪除」或「🗑 全刪」"
            )
        if unmatched:
            u_nums = "、".join(str(n) for n in unmatched[:8])
            if len(unmatched) > 8:
                u_nums += f" 等共 {len(unmatched)} 句"
            extra_rec = "（已啟動防斷鏈續接後面全部歌詞）" if recovered else ""
            detail_blocks.append(
                f"🔴 【疑似未匹配 {len(unmatched)} 句】第 {u_nums} 行以「紅色」標註{extra_rec}：\n"
                f"  • 多貼／沒唱到 → 點「🗑 刪此行」\n"
                f"  • 伴奏太重沒對準 → 邊聽邊按「F2」重新打點"
            )
        if not supplemented and not unmatched:
            detail_blocks.append("小技巧：點擊底部時間軸任一字幕色塊、或雙擊左側歌詞行，立刻聽音確認音畫是否對上！")

        if supplemented:
            self.txt_lyrics.scroll_to_line(supplemented[0])
            self._set_status(
                f"✨ 對齊完成共 {len(aligned_lines)} 句 · 🟦 AI 補詞 {len(supplemented)} 句待審（點上方「⬇ 下個」試聽確認）"
                + (f" · 🔴 紅字 {len(unmatched)} 句" if unmatched else ""),
                "#5EEAD4",
            )
        elif unmatched:
            self.txt_lyrics.scroll_to_line(unmatched[0])
            extra_rec = "（已啟動防斷鏈續接後面全部歌詞）" if recovered else ""
            self._set_status(
                f"⚠️ 對齊完成！共 {len(aligned_lines)} 句，已用紅字標出 {len(unmatched)} 句疑似未匹配{extra_rec}",
                "#FDA4AF",
            )
        else:
            self._set_status(f"✨ AI 對齊完成！共 {len(aligned_lines)} 句（點下方色塊或按空白鍵即可確認對軸）", "#34D399")

        self.save_session_state()
        self._refresh_dual_short_ui()
        self.update_live_preview()
        QMessageBox.information(self, "AI 對齊＆掃漏詞完成", "\n\n".join(detail_blocks))

    def _on_align_cancelled(self):
        self.progress_bar.setValue(0)
        self._set_status("⏹ 已取消 AI 強制對齊", "#F59E0B")

    def _on_align_error(self, err: str):
        self._set_status("AI 對齊失敗", "#F43F5E")
        QMessageBox.critical(self, "AI 強制對齊失敗", err)

    def start_missing_lyrics_at_time(self, t_click: float):
        """從底部時間軸右鍵觸發：自動找出點擊處所屬的空白區段並進行高速局部人聲辨識。"""
        if self.audio_duration <= 0.2:
            QMessageBox.warning(self, "尚未載入音訊", "請先載入音樂檔，再使用時間軸 AI 局部補詞。")
            return
        subs, _ = self._get_cached_subtitles()
        dur = float(self.audio_duration)
        t_c = max(0.0, min(dur, float(t_click)))

        # 找出包圍 t_c 的相鄰歌詞空檔 [prev_e, next_s]
        prev_e = 0.0
        next_s = dur
        for s_t, e_t, _ in subs:
            if e_t <= t_c + 0.15:
                prev_e = max(prev_e, float(e_t))
            elif s_t >= t_c - 0.15:
                next_s = min(next_s, float(s_t))
                break

        if next_s - prev_e >= 1.2:
            ws = max(0.0, prev_e - 0.25)
            we = min(dur, next_s + 0.25)
            # 若空檔很長（例如 > 25s），以點擊點為中心取 20s 範圍保持高速回應
            if we - ws > 24.0:
                ws = max(ws, t_c - 8.0)
                we = min(we, t_c + 12.0)
        else:
            ws = max(0.0, t_c - 5.0)
            we = min(dur, t_c + 9.0)

        self.start_missing_lyrics_thread(time_window=(round(ws, 2), round(we, 2)))

    def start_missing_lyrics_thread(self, time_window: Optional[Tuple[float, float]] = None):
        if not HAS_ALIGNER:
            QMessageBox.critical(self, "模組缺少", "找不到 lyrics_aligner.py 或未安裝 stable-ts。")
            return
        if self.is_aligning or self.is_rendering:
            return
        a_path = self.ent_audio.text().strip()
        if not a_path or not os.path.exists(a_path):
            QMessageBox.critical(self, "素材缺少", "請先在左上角選擇音樂檔！")
            return

        raw_lyrics = self.txt_lyrics.toPlainText().strip()
        existing_subs, _ = self._get_cached_subtitles()

        # 若使用者貼了純文字歌詞但還沒跑過時間軸對齊，提示先執行強制對齊再掃漏詞
        if time_window is None and raw_lyrics and not existing_subs:
            QMessageBox.information(
                self,
                "請先產生時間軸",
                "目前歌詞框內有純文字歌詞但尚未對齊時間軸。\n\n"
                "• 建議先點擊「✨ AI 強制對齊」，對齊完成後再按「🎙️ AI 補漏詞」掃描空白漏掉的段落。\n"
                "• 若想直接整首歌由 AI 從零聽寫歌詞，請先清空歌詞框後再按「🎙️ AI 補漏詞」。",
            )
            return

        self.stop_preview_playback()
        model_size = self.cb_align_model.currentText().split()[0].strip()
        lang_raw = self.cb_align_lang.currentText().strip()
        language = "auto" if lang_raw == "自動偵測" else lang_raw.split()[0].strip()
        vocal_sep = self.sw_vocal_sep.isChecked()

        self.cancel_align_event.clear()
        self.is_aligning = True
        self._set_busy(True)
        self.progress_bar.setValue(0)
        if time_window is not None:
            self._set_status(
                f"🎙️ 啟動 AI 局部人聲補漏詞（{self._format_mmss_short(time_window[0])} ~ {self._format_mmss_short(time_window[1])}）...",
                "#38BDF8",
            )
        elif existing_subs:
            self._set_status("🎙️ 正在掃描空白段落人聲並辨識漏掉的歌詞（可隨時按取消）...", "#38BDF8")
        else:
            self._set_status("🎙️ 歌詞欄空白，啟動全曲 AI 人聲聽寫模式（可隨時按取消）...", "#38BDF8")

        self._start_bg_thread(
            target=self._run_missing_lyrics_detect,
            args=(a_path, list(existing_subs), language, model_size, vocal_sep, time_window),
        )

    def _run_missing_lyrics_detect(self, audio_path, existing_subs, language, model_size, vocal_sep, time_window):
        def _on_prog(pct, msg):
            self._signals.progress.emit(float(pct), msg, "#38BDF8" if pct < 100 else "#34D399")

        try:
            res = lyrics_aligner.detect_missing_lyrics(
                media_path=audio_path,
                existing_subtitles=existing_subs,
                language=language,
                model_size=model_size,
                vocal_separation=vocal_sep,
                time_window=time_window,
                cancel_event=self.cancel_align_event,
                progress_callback=_on_prog,
            )
            self._signals.missingLyricsDone.emit(res)
        except InterruptedError:
            self._signals.alignCancelled.emit()
        except Exception as e:
            logger.exception("AI 人聲補漏詞執行緒發生錯誤")
            self._signals.missingLyricsError.emit(str(e))
        finally:
            self._signals.workerFinished.emit("align")

    def _preview_missing_lyric_snippet(self, s_t: float, e_t: float):
        """供 MissingLyricsDialog 內按「▶ 試聽」即時定位並播放該段原音核對（不與 9:16 循環衝突，播完自動停）。"""
        if self.audio_duration <= 0 or not self.ent_audio.text().strip():
            return
        pre = max(0.0, float(s_t) - 0.25)
        stop_at = min(float(self.audio_duration), max(pre + 0.6, float(e_t) + 0.35))
        self.seek_to(pre)
        self._snippet_stop_at = stop_at
        self.start_preview_playback()
        self._set_status(f"🎧 試聽 AI 辨識句（{self._format_mmss_short(s_t)} ~ {self._format_mmss_short(e_t)}）", "#34D399")

    def _insert_detected_missing_lyrics(
        self,
        chosen_items: List[dict],
        mark_as_review: bool = True,
        mark_as_supplemented: bool = False,
    ):
        """將 AI 辨識漏詞依時間順序寫入歌詞框，精準保留既有紅字與青綠補詞標記並更新逐字快取。"""
        if not chosen_items:
            return

        orig_all = self.txt_lyrics.toPlainText().splitlines()
        raw_lines: List[str] = []
        existing_unmatched: Set[int] = set()
        existing_supp: Set[int] = set()
        for old_ln, ln in enumerate(orig_all, start=1):
            if ln.strip():
                raw_lines.append(ln)
                if old_ln in self.unmatched_lines:
                    existing_unmatched.add(len(raw_lines))
                if old_ln in self.supplemented_lines:
                    existing_supp.add(len(raw_lines))
        new_unmatched_set: Set[int] = set()
        new_supp_set: Set[int] = set()

        new_cache_entries: List[dict] = list(self.aligned_lines_cache or [])
        for it in chosen_items:
            s_t = max(0.0, float(it["start"]))
            e_t = max(s_t + 0.25, float(it["end"]))
            txt = str(it["text"]).strip()
            if not txt:
                continue
            ts_s = lyrics_aligner.format_timestamp_mmss(s_t, with_ms=True)
            ts_e = lyrics_aligner.format_timestamp_mmss(e_t, with_ms=True)
            raw_lines.append(f"{ts_s}-{ts_e}, {txt}")
            new_ln_no = len(raw_lines)
            if mark_as_supplemented:
                new_supp_set.add(new_ln_no)
            elif mark_as_review:
                new_unmatched_set.add(new_ln_no)
            new_cache_entries.append({
                "start": round(s_t, 2),
                "end": round(e_t, 2),
                "text": txt,
                "words": list(it.get("words") or []),
                "unmatched": bool(mark_as_review and not mark_as_supplemented),
                "supplemented": bool(mark_as_supplemented),
            })

        combined_unmatched = existing_unmatched | new_unmatched_set
        combined_supp = existing_supp | new_supp_set
        sorted_lines, remapped_unmatched, remapped_supp, _ = self._sort_lyrics_with_marks(
            raw_lines, combined_unmatched, combined_supp
        )
        new_cache_entries.sort(key=lambda x: float(x.get("start", 0.0)))

        self.aligned_lines_cache = new_cache_entries
        self.session_rendered = False
        self.txt_lyrics.setPlainText("\n".join(sorted_lines))
        self._apply_unmatched_marks(sorted(remapped_unmatched))
        self._apply_supplemented_marks(sorted(remapped_supp))
        self._sync_timeline()
        self.save_session_state()
        self._refresh_dual_short_ui(sync_tl=False)
        self.update_live_preview()

        if mark_as_supplemented and remapped_supp:
            first_new = min(remapped_supp)
            self.txt_lyrics.scroll_to_line(first_new)
            self._set_status(f"✨ 已直接補入 {len(chosen_items)} 句青綠標註 AI 補詞（點上方「⬇ 下個」試聽保留或刪除）", "#5EEAD4")
        else:
            if mark_as_review and remapped_unmatched:
                first_new = min(remapped_unmatched)
                self.txt_lyrics.scroll_to_line(first_new)
            self._set_status(f"🎙️ 已成功補入 {len(chosen_items)} 句 AI 辨識歌詞並依時間排序！", "#34D399")

    def _on_missing_lyrics_done(self, res: dict):
        self.progress_bar.setValue(1000)
        candidates = res.get("candidates") or []
        if not candidates:
            self._set_status("🎙️ 掃描完成：沒有在空白段落偵測到漏掉的人聲歌詞", "#34D399")
            QMessageBox.information(
                self,
                "沒有偵測到漏詞",
                "AI 已掃描空白時段，未偵測到漏掉的人聲歌詞！\n\n"
                "若確定某段有歌聲但伴奏太重沒聽清楚，建議開啟「分離 (Demucs)」或改用 medium / large-v3-turbo 模型再掃描一次。",
            )
            return

        # 方式 B：不跳視窗打斷，直接依時間順序插入編輯框與時間軸並標上「青綠色 AI 補詞」供即時試聽保留／刪除！
        self._insert_detected_missing_lyrics(candidates, mark_as_review=False, mark_as_supplemented=True)
        first_s = float(candidates[0].get("start", 0.0))
        if self.audio_duration > 0:
            self.seek_to(max(0.0, first_s - 0.30))

    def _on_missing_lyrics_error(self, err: str):
        self._set_status("AI 補漏詞失敗", "#F43F5E")
        QMessageBox.critical(self, "AI 補漏詞失敗", err)



    def open_local_translate_dialog(self):
        """開啟 100% 本機免費防跑版歌詞翻譯視窗（直連 Ollama / LM Studio）。"""
        from ui_widgets import LocalTranslateDialog

        def _on_apply(new_text: str, label: str):
            self._push_undo_snapshot("本機免費翻譯前")
            self.session_rendered = False
            self.txt_lyrics.setPlainText(new_text)
            self._sync_timeline()
            self.save_session_state()
            self._refresh_dual_short_ui(sync_tl=False)
            self.update_live_preview()
            self._set_status(f"✅ 已套用{label}至歌詞編輯框", "#34D399")

        def _on_prefs_changed(url: str, model: str, lang: str, bilingual: bool):
            if url:
                self.local_translate_url = url
            if model:
                self.local_translate_model = model
            if lang:
                self.local_translate_lang = lang
            self.local_translate_bilingual = bool(bilingual)

        dlg = LocalTranslateDialog(
            song_title=self.ent_song_title.text().strip(),
            raw_lyrics=self.txt_lyrics.toPlainText(),
            initial_base_url=getattr(self, "local_translate_url", "http://localhost:11434/v1"),
            initial_model=getattr(self, "local_translate_model", "qwen2.5:7b"),
            initial_lang=getattr(self, "local_translate_lang", "繁體中文（台灣慣用語）"),
            initial_bilingual=bool(getattr(self, "local_translate_bilingual", True)),
            on_apply_lyrics=_on_apply,
            on_prefs_changed=_on_prefs_changed,
            parent=self,
        )
        dlg.exec()
        self.save_last_config()

    # ==================== 起唱校正與單句重對齊 ====================
    def start_onset_check(self):
        if self.is_aligning or self.is_rendering:
            return
        path = self.ent_audio.text().strip()
        text = self.txt_lyrics.toPlainText()
        rows = deepcopy(self.aligned_lines_cache)
        if not HAS_ALIGNER or not os.path.isfile(path) or not rows:
            QMessageBox.information(self, "起唱校正", "請先載入音樂與已對齊的歌詞。")
            return
        if self.keep_srt.isChecked() and any(r.get("srt_anchor") for r in rows):
            QMessageBox.information(self, "起唱校正", "目前保留匯入的字幕時間，請先關閉再校正。")
            return
        raw = text.splitlines()
        if len(raw) != len(rows):
            QMessageBox.information(self, "起唱校正", "歌詞行數與逐字時間軸不符，已保留現有時間。")
            return
        for line, row in zip(raw, rows):
            start, end = lyrics_aligner.extract_line_range(line)
            if (start is None or abs(start - row["start"]) > .01
                    or self._strip_line_timestamp(line).strip() != row["text"].strip()):
                QMessageBox.information(self, "起唱校正", "歌詞與逐字時間軸不符，已保留現有時間。")
                return
            if end is not None:
                row["end"] = round(end, 2)
        self.stop_preview_playback()
        self.cancel_align_event.clear()
        self.is_aligning = True
        self._set_busy(True)
        self.progress_bar.setValue(0)
        self._start_bg_thread(target=self._run_onset_check,
                              args=(path, text, rows, deepcopy(self.aligned_lines_cache)))

    def _run_onset_check(self, path, text, rows, original):
        try:
            vocals = lyrics_aligner.separate_vocals_demucs(
                path, progress_callback=lambda p, msg: self._signals.progress.emit(float(p), msg, "#38BDF8"),
                cancel_event=self.cancel_align_event)
            review = lyrics_aligner._refine_vocal_starts(rows, vocals)
            if self.cancel_align_event.is_set():
                raise InterruptedError
            self._signals.onsetDone.emit(dict(path=path, text=text, rows=rows, original=original, review=review))
        except InterruptedError:
            self._signals.alignCancelled.emit()
        except Exception as exc:
            logger.exception("起唱校正失敗")
            self._signals.alignError.emit(str(exc))
        finally:
            self._signals.workerFinished.emit("align")

    def _on_onset_done(self, result):
        if (self.txt_lyrics.toPlainText() != result["text"] or self.ent_audio.text().strip() != result["path"]
                or self.aligned_lines_cache != result["original"]):
            self._set_status("素材或歌詞已變動，未套用起唱校正。", "#F59E0B")
            return
        self.progress_bar.setValue(1000)
        lines = result["text"].splitlines()
        changed = []
        for i, (old, new) in enumerate(zip(self.aligned_lines_cache, result["rows"])):
            if old["start"] != new["start"]:
                changed.append(i)
                lines[i] = lyrics_aligner.set_line_range(lines[i], new["start"], new["end"])
        msg = "起唱點無需更動"
        if changed:
            self._push_undo_snapshot("起唱校正")
            for i in changed:
                self.aligned_lines_cache[i] = result["rows"][i]
            msg = "已校正第 " + "、".join(str(i + 1) for i in changed) + " 行起唱點"
            self._apply_lines_and_refresh(lines, set(self.unmatched_lines), status_msg=msg,
                                          supplemented_set=set(self.supplemented_lines))
        if result["review"]:
            msg += "。保留原時間，建議試聽第 " + "、".join(map(str, result["review"])) + " 行"
        self._set_status(msg, "#F59E0B" if result["review"] else "#34D399")

    def start_realign_single_line(self, line_no: int):
        """只對指定行號在前後鄰句之間執行極速局部強制對齊，免重跑整首歌。"""
        if not HAS_ALIGNER or self.is_aligning or self.is_rendering:
            return
        a_path = self.ent_audio.text().strip()
        if not a_path or not os.path.exists(a_path):
            QMessageBox.warning(self, "尚未載入音訊", "請先載入音樂檔，再使用單句局部重對齊。")
            return
        lines = self.txt_lyrics.toPlainText().splitlines()
        if not (1 <= line_no <= len(lines)):
            return
        raw_ln = lines[line_no - 1]
        clean_txt = self._strip_line_timestamp(raw_ln).strip()
        if not clean_txt:
            QMessageBox.information(self, "空白行", f"第 {line_no} 行為空，無法重對齊。")
            return

        dur = float(self.audio_duration) if self.audio_duration > 0.2 else 300.0
        cur_s, cur_e = lyrics_aligner.extract_line_range(raw_ln)

        # 自動推算包圍此句的上下鄰句時間邊界
        prev_e = 0.0
        for i in range(line_no - 2, -1, -1):
            ps, pe = lyrics_aligner.extract_line_range(lines[i])
            if pe is not None:
                prev_e = float(pe)
                break
            if ps is not None:
                prev_e = float(ps) + 1.5
                break
        next_s = dur
        for i in range(line_no, len(lines)):
            ns, _ = lyrics_aligner.extract_line_range(lines[i])
            if ns is not None:
                next_s = float(ns)
                break

        if next_s - prev_e >= 1.2:
            ws = max(0.0, prev_e - 0.5)
            we = min(dur, next_s + 0.5)
            # 若間奏非常長（> 24s），以目前時間點為中心收斂在 24s 內保持精準
            if we - ws > 24.0 and cur_s is not None:
                ws = max(ws, float(cur_s) - 10.0)
                we = min(we, float(cur_e or (cur_s + 3.0)) + 10.0)
        elif cur_s is not None:
            ws = max(0.0, float(cur_s) - 5.0)
            we = min(dur, float(cur_e or (cur_s + 3.0)) + 5.0)
        else:
            ws = max(0.0, float(self.preview_time) - 4.0)
            we = min(dur, float(self.preview_time) + 8.0)

        model_size = self.cb_align_model.currentText().split()[0]
        lang_sel = self.cb_align_lang.currentText()
        language = "auto" if lang_sel.startswith("自動") else lang_sel.split()[0]
        only_voice_freq = self.sw_voice_filter.isChecked()

        self.stop_preview_playback()
        self.cancel_align_event.clear()
        self.is_aligning = True
        self._set_busy(True)
        self.progress_bar.setValue(0)
        self._set_status(f"🎯 正在局部重對齊第 {line_no} 行（{lyrics_aligner.format_timestamp_mmss(ws, False)}~{lyrics_aligner.format_timestamp_mmss(we, False)}）...", "#38BDF8")

        self._start_bg_thread(
            target=self._run_realign_single_line,
            args=(line_no, a_path, clean_txt, ws, we, language, model_size, only_voice_freq,
                  self.sw_vocal_sep.isChecked()),
        )

    def _run_realign_single_line(self, line_no, audio_path, clean_txt, ws, we, language, model_size, only_voice_freq, vocal_sep=False):
        def _on_prog(pct, msg):
            self._signals.progress.emit(float(pct), msg, "#38BDF8" if pct < 100 else "#34D399")
        try:
            res = lyrics_aligner.realign_single_line(
                media_path=audio_path,
                line_text=clean_txt,
                win_start=ws,
                win_end=we,
                language=language,
                model_size=model_size,
                only_voice_freq=only_voice_freq,
                vocal_separation=vocal_sep,
                cancel_event=self.cancel_align_event,
                progress_callback=_on_prog,
            )
            self._signals.realignSingleDone.emit(int(line_no), res)
        except InterruptedError:
            self._signals.alignCancelled.emit()
        except Exception as e:
            logger.exception("單句局部重對齊失敗")
            self._signals.realignSingleError.emit(str(e))
        finally:
            self._signals.workerFinished.emit("align")

    def _on_realign_single_done(self, line_no: int, res: dict):
        lines = self.txt_lyrics.toPlainText().splitlines()
        if not (1 <= line_no <= len(lines)):
            return
        self._push_undo_snapshot(f"局部重對齊第 {line_no} 行")
        new_s = float(res["start"])
        new_e = float(res["end"])
        old_line = lines[line_no - 1]
        old_s, _ = lyrics_aligner.extract_line_range(old_line)
        clean_txt = self._strip_line_timestamp(old_line).strip()
        lines[line_no - 1] = lyrics_aligner.set_line_range(old_line, new_s, new_e)

        # 同步更新 aligned_lines_cache 逐字時間
        updated_cache = False
        if self.aligned_lines_cache and old_s is not None:
            for item in self.aligned_lines_cache:
                if abs(float(item.get("start", -99)) - old_s) <= 0.12 and str(item.get("text", "")).strip() == clean_txt:
                    item["start"] = round(new_s, 2)
                    item["end"] = round(new_e, 2)
                    item["words"] = list(res.get("words") or [])
                    item["unmatched"] = not bool(res.get("matched", True))
                    updated_cache = True
                    break
        if not updated_cache:
            self.aligned_lines_cache.append({
                "start": round(new_s, 2),
                "end": round(new_e, 2),
                "text": clean_txt,
                "words": list(res.get("words") or []),
                "unmatched": not bool(res.get("matched", True)),
                "supplemented": False,
            })
            self.aligned_lines_cache.sort(key=lambda x: float(x.get("start", 0.0)))

        new_u = set(self.unmatched_lines)
        if res.get("matched", True):
            new_u.discard(line_no)
        sorted_lines, sorted_u, sorted_s, new_ln = self._sort_lyrics_with_marks(
            lines, new_u, set(self.supplemented_lines), focus_idx_0=line_no - 1
        )
        self.progress_bar.setValue(1000)
        s_str = lyrics_aligner.format_timestamp_mmss(new_s, True)
        e_str = lyrics_aligner.format_timestamp_mmss(new_e, True)
        self._apply_lines_and_refresh(
            sorted_lines, sorted_u, focus_line_1=new_ln,
            status_msg=f"🎯 第 {new_ln} 行已局部重對齊：{s_str} → {e_str}",
            status_col="#34D399",
            supplemented_set=sorted_s,
        )
        self.seek_to(max(0.0, new_s - 0.2))

    def _on_realign_single_error(self, err: str):
        self.progress_bar.setValue(0)
        self._set_status("單句局部重對齊失敗", "#F43F5E")
        QMessageBox.warning(self, "單句局部重對齊失敗", err)
