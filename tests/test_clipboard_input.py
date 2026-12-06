import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import tkinter as tk
from clipboard_input import ClipboardLinkText,clipboard_links

class LinkParsingTests(unittest.TestCase):
    def test_multiline(self):self.assertEqual(clipboard_links('  https://example.com/1\r\n\r\nhttps://example.com/2  '),'https://example.com/1\nhttps://example.com/2')
    def test_markdown_link(self):self.assertEqual(clipboard_links('[视频](https://www.youtube.com/watch?v=WrcLcY5oFYo)'),'https://www.youtube.com/watch?v=WrcLcY5oFYo')
    def test_bilibili_share_title(self):self.assertEqual(clipboard_links('【MG动态设计赏析】https://www.bilibili.com/video/BV1xQJz6zES8'),'https://www.bilibili.com/video/BV1xQJz6zES8')
    def test_no_plain_secret_or_invalid_clipboard(self):
        for text in ['','some unrelated text','password=sample','https://u:p@example.com/','https://example.com/?sessionid=sample','https://example.com/a\nother notes','https://example.com/with space']:
            self.assertIsNone(clipboard_links(text))
    def test_bounded(self):self.assertIsNone(clipboard_links('\n'.join('https://example.com/'+str(n) for n in range(101))))

class NativeWidgetTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk();self.root.withdraw();self.calls=0;self.value='https://example.com/new';self.messages=[]
        def reader():self.calls+=1;return self.value
        self.widget=ClipboardLinkText(self.root,on_status=self.messages.append,clipboard_reader=reader)
        self.widget.insert('1.0','https://example.com/original')
    def tearDown(self):self.root.destroy()
    def test_no_background_read(self):self.root.update();self.assertEqual(self.calls,0)
    def test_click_replaces_selects_and_does_not_submit(self):
        self.assertTrue(self.widget.bind('<Button-1>'));self.assertEqual(self.widget.paste_replace(),'break');self.assertEqual(self.widget.get('1.0','end-1c'),self.value);self.assertEqual(self.calls,1);self.assertEqual(self.widget.get('sel.first','sel.last'),self.value);self.assertIn('开始下载',self.messages[-1])
    def test_invalid_clipboard_preserves_current(self):
        self.value='unrelated text';self.widget.paste_replace();self.assertEqual(self.widget.get('1.0','end-1c'),'https://example.com/original');self.assertTrue(self.widget.tag_ranges('sel'))
    def test_replace_is_one_undo(self):
        self.widget.paste_replace();self.widget.undo_replace();self.assertEqual(self.widget.get('1.0','end-1c'),'https://example.com/original')
    def test_control_a_and_context_menu(self):
        self.assertTrue(self.widget.bind('<Control-a>'));self.widget.select_all();self.assertEqual(self.widget.get('sel.first','sel.last'),'https://example.com/original');self.assertEqual(self.widget.menu.entrycget(1,'label'),'全选')
    def test_second_click_no_duplicate(self):
        self.widget.paste_replace();self.widget.paste_replace();self.assertEqual(self.widget.get('1.0','end-1c'),self.value);self.assertEqual(self.calls,2)

if __name__=='__main__':unittest.main(verbosity=2)
