"""Read clipboard only on an explicit click/paste; never submit or monitor it."""
import re
import tkinter as tk
from common import DownloadError,public_url

def clipboard_links(value):
    if not isinstance(value,str) or not value.strip() or len(value)>100_000:return None
    lines=[line.strip() for line in value.splitlines() if line.strip()]
    if len(lines)>100:return None
    cleaned=[]
    for line in lines:
        # Bilibili's normal Share/Copy action prefixes a bracketed video title.
        share=re.fullmatch(r'【[^\r\n]*】\s*(https?://\S+)',line)
        if share:line=share[1]
        match=re.fullmatch(r'\[[^\]\r\n]*\]\((https?://[^\s]+)\)',line)
        if match:line=match[1]
        if line.startswith('<') and line.endswith('>'):line=line[1:-1]
        try:public_url(line)
        except (DownloadError,ValueError):return None
        if any(ch.isspace() for ch in line):return None
        cleaned.append(line)
    return '\n'.join(cleaned)

class ClipboardLinkText(tk.Text):
    def __init__(self,master,*,on_status=None,clipboard_reader=None,**kwargs):
        super().__init__(master,undo=True,maxundo=30,**kwargs)
        self._reader=clipboard_reader or self.clipboard_get
        self._status=on_status or (lambda message:None)
        self.bind('<Button-1>',self.paste_replace)
        self.bind('<Control-a>',self.select_all);self.bind('<Control-A>',self.select_all)
        self.bind('<<Paste>>',self.paste_replace)
        self.bind('<Button-3>',self.show_menu)
        self.menu=tk.Menu(self,tearoff=False)
        self.menu.add_command(label='用剪贴板链接替换',command=self.paste_replace)
        self.menu.add_command(label='全选',command=self.select_all)
        self.menu.add_command(label='复制选中内容',command=lambda:self.event_generate('<<Copy>>'))
        self.menu.add_separator();self.menu.add_command(label='撤销替换',command=self.undo_replace)
    def select_all(self,event=None):
        self.focus_set();self.tag_add('sel','1.0','end-1c');self.mark_set('insert','end-1c')
        return 'break'
    def paste_replace(self,event=None):
        self.focus_set()
        try:value=clipboard_links(self._reader())
        except (tk.TclError,TypeError):value=None
        if value is None:
            self.select_all();self._status('剪贴板没有可用网页链接，已选中原内容，可直接输入。')
            return 'break'
        if self.get('1.0','end-1c')!=value:
            self.edit_separator();auto=self.cget('autoseparators');self.configure(autoseparators=False)
            try:self.delete('1.0','end');self.insert('1.0',value)
            finally:self.configure(autoseparators=auto)
            self.edit_separator()
        self.select_all();self._status(f'已从剪贴板替换 {len(value.splitlines())} 条链接；点击“开始下载”开始。')
        return 'break'
    def undo_replace(self):
        try:self.edit_undo()
        except tk.TclError:pass
    def show_menu(self,event):
        try:self.menu.tk_popup(event.x_root,event.y_root)
        finally:self.menu.grab_release()
        return 'break'
