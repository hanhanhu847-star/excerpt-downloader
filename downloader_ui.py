"""Visual tokens for the native downloader. No download or queue logic."""
import tkinter as tk
from tkinter import ttk, font as tkfont
import ctypes
from ctypes import wintypes
import os
import base64
import math
import struct

BG='#F1ECE1'
PAPER='#FFFCF5'
LINE='#D8D0BF'
TEXT='#192C3C'
MUTED='#4F5D62'
BLUE='#23577B'
NAVY='#122A3E'
GOLD='#D6AB69'
HERO_TILE='#1B394E'
PALE='#E8EBDD'
QUIET='#F6F0E3'
FONT='Microsoft YaHei UI'
BODY_SIZE=11


def enable_native_dpi():
    # Pythonw is also used by other programs; opt in only in this app, before any HWND.
    # Tk 8.6 sizes text at startup. System awareness avoids stretching on the main display.
    if os.name=='nt':
        ctypes.windll.user32.SetProcessDPIAware()


def pixels(root,value):
    return round(value*root.winfo_fpixels('1i')/96)


def _primary_work_area(root):
    if os.name=='nt':
        area=wintypes.RECT()
        # SPI_GETWORKAREA excludes the taskbar, even when it is not at the bottom.
        if ctypes.windll.user32.SystemParametersInfoW(0x0030,0,ctypes.byref(area),0):
            if area.right>area.left and area.bottom>area.top:
                return area.left,area.top,area.right,area.bottom
    return 0,0,root.winfo_screenwidth(),root.winfo_screenheight()


def _window_frame(root):
    if os.name=='nt':
        rect=wintypes.RECT()
        # Match Tk's ordinary resizable window with a title bar, not its client area.
        adjust=ctypes.windll.user32.AdjustWindowRectExForDpi
        if adjust(ctypes.byref(rect),0x00CF0000,False,0,round(root.winfo_fpixels('1i'))):
            return rect.right-rect.left,rect.bottom-rect.top
    return pixels(root,16),pixels(root,40)


def size_main_window(root):
    left,top,right,bottom=_primary_work_area(root)
    frame_w,frame_h=_window_frame(root)
    avail_w=max(1,right-left-frame_w-pixels(root,16))
    avail_h=max(1,bottom-top-frame_h-pixels(root,16))
    width=min(pixels(root,1160),avail_w)
    height=min(pixels(root,830),avail_h)
    x=left+max(0,(right-left-width-frame_w)//2)
    y=top+max(0,(bottom-top-height-frame_h)//2)
    root.minsize(min(pixels(root,900),avail_w),min(pixels(root,760),avail_h))
    root.geometry(f'{width}x{height}+{x}+{y}')


def setup(root):
    for name in ('TkDefaultFont','TkTextFont','TkMenuFont','TkHeadingFont','TkCaptionFont','TkSmallCaptionFont','TkTooltipFont'):
        tkfont.nametofont(name,root=root).configure(family=FONT,size=BODY_SIZE)
    for widget in ('TEntry','TCombobox','TSpinbox'):
        root.option_add(f'*{widget}*font','TkTextFont',60)
    root.option_add('*Listbox*font','TkTextFont',60)
    root.configure(background=BG)
    style=ttk.Style(root)
    style.theme_use('clam')
    style.configure('.',font='TkDefaultFont',background=BG,foreground=TEXT,
                    bordercolor=LINE,lightcolor=LINE,darkcolor=LINE,focuscolor=BLUE)
    style.configure('TFrame',background=BG)
    style.configure('Panel.TFrame',background=PAPER)
    style.configure('Card.TFrame',background=PAPER,relief='solid',borderwidth=1,bordercolor=LINE,lightcolor=LINE,darkcolor=LINE)
    style.configure('Feedback.TFrame',background='#F1EBDE')
    style.configure('Feedback.TLabel',background='#F1EBDE',foreground=TEXT)
    style.configure('Guide.TLabel',background=PAPER,foreground=TEXT,font=(FONT,BODY_SIZE,'bold'))
    style.configure('PaperIndex.TLabel',background=PAPER,foreground='#805322',font=('Consolas',12,'bold'))
    style.configure('Index.TLabel',background=BG,foreground='#805322',font=('Consolas',12,'bold'))
    style.configure('HeroCaption.TLabel',background=NAVY,foreground=GOLD,font=(FONT,10))
    style.configure('HeroRunning.TLabel',background=HERO_TILE,foreground='#FFD9A2',font=(FONT,17,'bold'))
    style.configure('Hero.TFrame',background=NAVY)
    style.configure('TLabel',background=BG,foreground=TEXT)
    style.configure('Muted.TLabel',foreground=MUTED)
    style.configure('Panel.TLabel',background=PAPER,foreground=TEXT)
    style.configure('PanelMuted.TLabel',background=PAPER,foreground=MUTED)
    style.configure('Section.TLabel',font=(FONT,13,'bold'),background=PAPER)
    style.configure('QueueHeading.TLabel',font=(FONT,14,'bold'))
    style.configure('HeroTitle.TLabel',font=(FONT,25,'bold'),background=NAVY,foreground=PAPER)
    style.configure('HeroMetric.TFrame',background=HERO_TILE)
    style.configure('HeroMetric.TLabel',font=(FONT,10),background=HERO_TILE,foreground='#E4E6E1')
    style.configure('HeroSub.TLabel',background=NAVY,foreground='#E4E6E1')
    style.configure('HeroCount.TLabel',font=(FONT,17,'bold'),background=HERO_TILE,foreground=PAPER)
    style.configure('TButton',padding=(12,6),background=PAPER,borderwidth=1,relief='flat',anchor='center')
    style.map('TButton',background=[('disabled','#EAE5DB'),('pressed','#E4E9E0'),('active',PALE)],
              foreground=[('disabled','#746E65')],bordercolor=[('focus',BLUE)])
    style.configure('Accent.TButton',background=BLUE,foreground='#FFFFFF',bordercolor=BLUE,
                    lightcolor=BLUE,darkcolor=BLUE,font=(FONT,12,'bold'),padding=(16,6))
    style.map('Accent.TButton',background=[('disabled','#E6E2D7'),('pressed','#0F334C'),('active','#2E6586')],
              foreground=[('disabled','#646D6C'),('!disabled','#FFFFFF')],bordercolor=[('focus','#402C16')])
    style.configure('Soft.TButton',background=PALE,foreground='#284B58',font=(FONT,BODY_SIZE,'bold'))
    style.configure('Soft.TMenubutton',background=PALE,foreground='#284B58',padding=(10,6),bordercolor=LINE)
    style.map('Soft.TMenubutton',background=[('active','#E4E9E0'),('pressed','#E4E9E0')])
    style.configure('Danger.TButton',background='#FFF7F6',foreground='#922B26',bordercolor='#E9B8B4')
    style.map('Danger.TButton',background=[('disabled','#EAE5DB'),('pressed','#F5C9C2'),('active','#FFE4DF')])
    style.configure('TEntry',padding=5,fieldbackground=PAPER,insertcolor=TEXT)
    style.configure('TCombobox',padding=4,fieldbackground=PAPER,arrowcolor=TEXT)
    style.map('TCombobox',fieldbackground=[('readonly',PAPER)],foreground=[('readonly',TEXT)],selectbackground=[('readonly',BLUE)],selectforeground=[('readonly',PAPER)])
    style.configure('TSpinbox',padding=3,fieldbackground=PAPER,arrowcolor=TEXT)
    style.configure('Panel.TCheckbutton',background=PAPER,padding=(0,2))
    style.map('Panel.TCheckbutton',background=[('active',PAPER)],indicatorcolor=[('selected',BLUE),('!selected',PAPER)])
    style.configure('Treeview',rowheight=max(pixels(root,32),tkfont.nametofont('TkDefaultFont',root=root).metrics('linespace')+9),background=PAPER,fieldbackground=PAPER,
                    foreground=TEXT,borderwidth=0,font='TkDefaultFont')
    style.configure('Treeview.Heading',font=(FONT,BODY_SIZE,'bold'),background='#E7E0D0',
                    foreground=TEXT,relief='flat',padding=(8,6))
    style.map('Treeview.Heading',background=[('active','#E7E0D0')])
    style.map('Treeview',background=[('selected','#DCE8EB')],foreground=[('selected','#173342')])
    style.configure('Vertical.TScrollbar',background='#CFC7B7',troughcolor=QUIET)
    style.configure('Horizontal.TScrollbar',background='#CFC7B7',troughcolor=QUIET)
    return style

def text_surface():
    return dict(background=QUIET,foreground=TEXT,insertbackground=BLUE,
                selectbackground='#C9DFE6',selectforeground=TEXT,relief='flat',
                highlightthickness=1,highlightbackground=LINE,highlightcolor=BLUE,
                padx=11,pady=8)

def table_tags(table):
    for n, bg in [('even',PAPER),('odd','#F6F1E6')]:
        table.tag_configure(n,background=bg)
    for n, fg in [('working','#23577B'),('success','#215D43'),('attention','#853A22')]:
        table.tag_configure(n,foreground=fg)

def tags(ix,state=''):
    cat={'running':'working','done':'success','failed':'attention','partial':'attention',
         'restricted':'attention','rate_limited':'attention','interrupted':'attention'}.get(state)
    return (('odd' if ix%2 else 'even'),cat) if cat else ('odd' if ix%2 else 'even',)


def section_title(parent,number,title,on_paper=False,side=None):
    box=ttk.Frame(parent,style='Panel.TFrame' if on_paper else 'TFrame')
    if side:
        box.pack(side=side)
    else:
        box.pack(anchor='w')
    ttk.Label(box,text=number,style='PaperIndex.TLabel' if on_paper else 'Index.TLabel').pack(side='left',padx=(0,9))
    ttk.Label(box,text=title,style='Section.TLabel' if on_paper else 'QueueHeading.TLabel').pack(side='left')
    return box


def _ticket_art(canvas):
    # Only redraw on resize. The deliberately restrained engraving never sits behind text.
    canvas.delete('engraving')
    w,h=canvas.winfo_width(),canvas.winfo_height()
    if w<110 or h<32:
        return
    for j in range(9):
        pts=[]
        for x in range(4,w-4,6):
            s=(x-4)/max(1,w-8)
            y=h*0.5 + (j-4)*3.2 + math.sin(s*math.tau*1.7+j*.40)*(5+7*math.sin(s*math.pi))
            pts.extend((x,y))
        if len(pts)>=4:
            canvas.create_line(*pts,fill='#6C5740' if j in (0,8) else '#385265',
                               width=1,smooth=True,tags='engraving')
    for f in (0.18,0.50,0.82):
        cx=w*f; cy=h/2
        canvas.create_polygon(cx,cy-5,cx+5,cy,cx,cy+5,cx-5,cy,
                              outline='#957343',fill=NAVY,width=1,tags='engraving')


def _ticket_icon(master,path):
    # Reuse the approved app artwork; extract its 48px PNG frame without imaging dependencies.
    try:
        d=path.read_bytes()
        count=struct.unpack_from('<H',d,4)[0]
        for i in range(min(count,32)):
            w,h,colors,res,planes,bpp,length,offset=struct.unpack_from('<BBBBHHII',d,6+i*16)
            if w==h==48 and d[offset:offset+8]==b'\x89PNG\r\n\x1a\n' and offset+length<=len(d):
                return tk.PhotoImage(master=master,data=base64.b64encode(d[offset:offset+length]).decode('ascii'))
    except (OSError,struct.error,tk.TclError):
        pass
    return None


def ticket_header(parent,icon_path):
    outer=ttk.Frame(parent,style='Hero.TFrame')
    outer.pack(fill='x')
    hero=ttk.Frame(outer,style='Hero.TFrame',padding=(15,10))
    hero.pack(fill='x')
    image=_ticket_icon(hero,icon_path)
    if image is not None:
        mark=ttk.Label(hero,image=image,background=NAVY)
        mark.ticket_image=image
        mark.pack(side='left',padx=(0,12))
    identity=ttk.Frame(hero,style='Hero.TFrame')
    identity.pack(side='left')
    ttk.Label(identity,text='摘录下载器',style='HeroTitle.TLabel').pack(anchor='w')
    ttk.Label(identity,text='视频、文字和图片，保存到本地',style='HeroSub.TLabel').pack(anchor='w',pady=(2,0))
    metrics=ttk.Frame(hero,style='Hero.TFrame')
    metrics.pack(side='right')
    counts={}
    for key,label in [('running','下载中'),('queued','排队中'),('done','已完成')]:
        tile=ttk.Frame(metrics,style='HeroMetric.TFrame',padding=(10,4))
        tile.pack(side='left',padx=(6,0))
        counts[key]=tk.StringVar(master=hero,value='0')
        ttk.Label(tile,textvariable=counts[key],style='HeroRunning.TLabel' if key=='running' else 'HeroCount.TLabel',
                  width=5,anchor='center').pack(fill='x')
        ttk.Label(tile,text=label,style='HeroMetric.TLabel',anchor='center').pack(fill='x')
    art=tk.Canvas(hero,width=20,height=49,background=NAVY,highlightthickness=0,borderwidth=0,takefocus=False)
    art.pack(side='left',fill='x',expand=True,padx=(14,9))
    art.bind('<Configure>',lambda event:_ticket_art(art))
    tk.Frame(outer,background=GOLD,height=2).pack(fill='x')
    return counts
