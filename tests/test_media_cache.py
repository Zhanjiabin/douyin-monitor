import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import media_cache


class MediaCacheTests(unittest.TestCase):
    def response(self,raw):
        response=Mock(status_code=200);response.iter_content.return_value=[raw]
        context=Mock();context.__enter__=Mock(return_value=response);context.__exit__=Mock(return_value=False)
        return context

    def test_heic_first_tries_jpeg_alternative_and_reuses_it(self):
        urls=['https://p3-sign.douyinpic.com/cover.heic','https://p3-sign.douyinpic.com/cover.jpeg']
        with tempfile.TemporaryDirectory() as folder,patch.object(media_cache,'MEDIA_DIR',Path(folder)):
            with patch.object(media_cache.requests,'get',side_effect=[self.response(b'\x00\x00\x00\x1cftypheic'),self.response(b'\xff\xd8\xfffixture')]) as get:
                result=media_cache.cache_images([urls,tuple(urls)])[tuple(urls)]
                self.assertTrue(result.endswith('.jpg'));self.assertEqual(get.call_count,2)
                self.assertEqual(media_cache.cache_image(urls),result)
                self.assertEqual(get.call_count,2)
            self.assertEqual(len(list(Path(folder).glob('*'))),1)

    def test_failed_variant_does_not_hide_later_valid_image(self):
        urls=['https://p3-sign.douyinpic.com/expired','https://p3-sign.douyinpic.com/current']
        with tempfile.TemporaryDirectory() as folder,patch.object(media_cache,'MEDIA_DIR',Path(folder)):
            with patch.object(media_cache.requests,'get',side_effect=[media_cache.requests.Timeout(),self.response(b'\x89PNG\r\n\x1a\nfixture')]) as get:
                self.assertTrue(media_cache.cache_image(urls).endswith('.png'));self.assertEqual(get.call_count,2)
            with patch.object(media_cache.requests,'get') as get:
                self.assertIsNone(media_cache.cache_image(['https://evil.example/x','http://p3-sign.douyinpic.com/x']))
                get.assert_not_called()

    def test_rejects_arbitrary_hosts_and_path_traversal(self):
        with patch("media_cache.requests.get") as get:
            for url in ("http://localhost/x", "https://evil.example/x", "https://douyinpic.com.evil.example/x"):
                self.assertIsNone(media_cache.cache_image(url))
            get.assert_not_called()
        for name in ("../douyin.db", "x.svg", "a"*64+".jpg/../db", "C:\\data\\db"):
            self.assertIsNone(media_cache.media_path(name))

    def test_image_is_persisted_and_reused_without_network(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(media_cache,"MEDIA_DIR",Path(folder)):
            response=Mock(status_code=200)
            response.iter_content.return_value=[b"\xff\xd8\xfffixture"]
            context=Mock()
            context.__enter__=Mock(return_value=response)
            context.__exit__=Mock(return_value=False)
            with patch("media_cache.requests.get",return_value=context) as get:
                url="https://p3-pc.douyinpic.com/avatar.jpg"
                first=media_cache.cache_image(url)
                self.assertTrue(first.startswith("/media/"))
                self.assertEqual(media_cache.cache_image(url),first)
                self.assertEqual(get.call_count,1)
                self.assertFalse(get.call_args.kwargs["allow_redirects"])
                self.assertEqual(media_cache.media_path(first.split('/')[-1]).read_bytes(),b"\xff\xd8\xfffixture")
