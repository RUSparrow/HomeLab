"""Тесты веб-плеера: python3 -m unittest web/files/test_media.py"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import media  # noqa: E402

PROBE = {
    "format": {"duration": "7200.5", "start_time": "0.000"},
    "streams": [
        {"codec_type": "video", "codec_name": "hevc", "profile": "Main 10", "width": 3840, "height": 1606,
         "pix_fmt": "yuv420p10le", "color_transfer": "smpte2084"},
        {"codec_type": "audio", "codec_name": "ac3", "channels": 6, "tags": {"language": "rus", "title": "DUB"},
         "disposition": {"default": 1}},
        {"codec_type": "audio", "codec_name": "eac3", "channels": 6, "tags": {"language": "eng"}},
        {"codec_type": "subtitle", "codec_name": "subrip", "tags": {"language": "rus", "title": "Forced"},
         "disposition": {"forced": 1}},
        {"codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle", "tags": {"language": "eng"}},
        {"codec_type": "video", "codec_name": "mjpeg", "disposition": {"attached_pic": 1}},
    ],
}


class ProbeTest(unittest.TestCase):
    def test_parse(self):
        info = media.parse_probe(PROBE)
        self.assertEqual(info["duration"], 7200.5)
        self.assertEqual(info["video"], {"codec": "hevc", "mime": "hvc1.2.4.L153.B0", "width": 3840, "height": 1606, "hdr": True})
        self.assertEqual([a["lang"] for a in info["audio"]], ["rus", "eng"])
        self.assertTrue(info["audio"][0]["default"])
        self.assertEqual([(s["text"], s["forced"]) for s in info["subs"]], [(True, True), (False, False)])

    def test_mime(self):
        self.assertEqual(media.codec_mime({"codec_name": "h264", "profile": "High", "pix_fmt": "yuv420p"}), "avc1.640033")
        self.assertIsNone(media.codec_mime({"codec_name": "h264", "profile": "High 10", "pix_fmt": "yuv420p10le"}))
        self.assertIsNone(media.codec_mime({"codec_name": "mpeg4"}))   # старые AVI — только перекодировать


class StreamTest(unittest.TestCase):
    info = media.parse_probe(PROBE)

    def test_original(self):
        cmd = media.stream_cmd("/m/f.mkv", 61.5, 1, "orig", self.info)
        self.assertEqual(cmd[cmd.index("-ss") + 1], "61.500")
        self.assertIn("0:a:1", cmd)
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "copy")
        self.assertIn("hvc1", cmd)
        self.assertEqual(cmd[-1], "pipe:1")

    def test_transcode_hdr(self):
        cmd = media.stream_cmd("/m/f.mkv", 0, 9, "720", self.info, hw=False)
        self.assertNotIn("-ss", cmd)
        self.assertIn("0:a:1", cmd)                       # номер дорожки не выходит за пределы
        vf = cmd[cmd.index("-vf") + 1]
        self.assertIn("min(1280,iw)", vf)
        self.assertIn("tonemap", vf)
        self.assertEqual(cmd[cmd.index("-maxrate") + 1], "4M")
        self.assertEqual(cmd[cmd.index("-bufsize") + 1], "8M")

    def test_transcode_vaapi(self):
        cmd = media.stream_cmd("/m/f.mkv", 0, 0, "1080", self.info, hw=True)
        self.assertLess(cmd.index("-init_hw_device"), cmd.index("-i"))
        self.assertTrue(cmd[cmd.index("-vf") + 1].endswith("format=nv12,hwupload"))
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "h264_vaapi")


class MiscTest(unittest.TestCase):
    def test_natural(self):
        names = ["Ep 10.avi", "Ep 2.avi", "Ep 1.avi"]
        self.assertEqual(sorted(names, key=media.natural), ["Ep 1.avi", "Ep 2.avi", "Ep 10.avi"])

    def test_is_video(self):
        self.assertTrue(media.is_video("Plex/a.MKV"))
        self.assertFalse(media.is_video("Plex/a.srt"))

    def test_watch(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = os.path.join(tmp, "data", "watch.json")
            w = media.Watch(f)
            w.set("Plex/a.mkv", 600, 6000)
            w.set("Plex/b.mkv", 5900, 6000)   # досмотрен до титров
            w.set("Plex/c.mkv", 10, 6000)     # только открыт
            w.set("Plex/gone.mkv", 600, 6000)
            again = media.Watch(f)
            self.assertEqual(again.get("Plex/a.mkv")["pos"], 600)
            self.assertEqual([p for p, _ in again.recent(lambda p: p != "Plex/gone.mkv")], ["Plex/a.mkv"])


if __name__ == "__main__":
    unittest.main()
