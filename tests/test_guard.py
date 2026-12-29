"""离线回归，运行 python -m unittest discover -s tests -v，无需模型和音频素材。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

from scripts import acoustic_review, review_audio, speech_review, tts_guard


class TextTests(unittest.TestCase):
    def test_legacy_ignore_list_cannot_suppress_single_characters(self):
        data = tts_guard.load_dict()
        data["ignore_chars"] = "得还重"
        data["safe_words"] = ["得", "还", "重"]
        _, _, warnings = tts_guard.apply_fix("得去还钱，重新开始。", data)
        self.assertTrue({"得", "还", "重"} <= {w["char"] for w in warnings})

    def test_de_targets_follow_context_and_spoken_offsets(self):
        text = "第三排，也得听得见。"
        checks = [
            dict(word="也得", char="得", reading="dei3"),
            dict(word="听得见", char="得", reading="de"),
        ]
        targets = tts_guard.listening_targets(text, text, checks=checks)
        self.assertEqual([(t["index"], t["reading"]) for t in targets], [(4, "dei3"), (6, "de")])
        self.assertFalse(tts_guard.listening_targets("记得去。", "记得去。"))

    def test_cuigeng_keeps_display_and_rejects_fourth_tone(self):
        display = "催更。"
        speak, _, _ = tts_guard.apply_fix(display)
        self.assertEqual(speak, "催耕。")
        row = dict(display=display, speak=speak, checks=tts_guard.listening_targets(display, speak))
        with patch.object(acoustic_review, "_syllables", return_value=["cui1", "geng4"]):
            result = acoustic_review.listen(np.ones(16000, dtype=np.float32), 16000, row)
        self.assertEqual((result[0]["expected"], result[0]["status"]), ("geng1", "mismatch"))
        self.assertEqual(row["display"], display)


class ReviewTests(unittest.TestCase):
    def test_vowel_evidence_alone_recommends_listening(self):
        text = "得多大声？"
        row = dict(speak=text, checks=tts_guard.listening_targets(text, text))
        with patch.object(acoustic_review, "_syllables", return_value=["de2", "duo1", "da4", "sheng1"]), \
                patch.object(acoustic_review, "_dei_evidence", return_value=12):
            readings = acoustic_review.listen(np.ones(16000, dtype=np.float32), 16000, row)
        self.assertEqual(readings[0]["status"], "vowel_match")
        speech_review._accept_take(row, readings, repaired=True)
        self.assertEqual(row["audio_status"], "review_recommended")
        self.assertTrue(row["repaired"])

    def test_long_retry_is_rejected_without_cutting_words(self):
        old = np.zeros(16000, dtype=np.int16)
        new = np.pad(np.full(18000, 3000, dtype=np.int16), 1000)
        with self.assertRaises(ValueError):
            speech_review._fit(old, new, 16000)

    def test_failed_review_keeps_input_and_reports_unprocessed_rows(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            args = SimpleNamespace(input=root/"in.json", out=root/"report.json", audio_dir=root,
                                   edge_voice=None, synthesize=False, output_dir=root/"out")
            checks = tts_guard.listening_targets("重新", "重新")
            segments = [dict(id=i, speak="重新", checks=checks) for i in ("a", "b")]
            args.input.write_text(json.dumps(dict(segments=segments)), encoding="utf8")
            source = root/"a.wav"
            wavfile.write(source, 16000, np.full(16000, 2000, dtype=np.int16))
            before = source.read_bytes()
            with patch.object(acoustic_review, "_syllables", return_value=["zhong4", "xin1"]):
                with self.assertRaisesRegex(ValueError, "重新"):
                    review_audio.run(args)
            report = json.loads(args.out.read_text("utf8"))
            self.assertEqual(report["status"], "blocked")
            self.assertEqual([r["audio_status"] for r in report["segments"]], ["blocked", "not_run"])
            self.assertFalse(args.output_dir.exists())
            self.assertEqual(before, source.read_bytes())
