import datetime as dt
import json
import math
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.error
import urllib.request
from pathlib import Path

import pystray
from PIL import Image, ImageDraw

APP = 'Claude Usage Tray'
BG='#1a1714'; PANEL='#2a2420'; FG='#faf7f2'; MUTED='#a8a29e'; ACCENT='#d97757'
GREEN='#34d399'; RED='#fb7185'; AMBER='#fbbf24'
REFRESH=180          # 秒；此端點有速率限制，太頻繁會回 429
MIN_MANUAL=30        # 手動更新最短間隔（秒）
REFRESH_COOLDOWN=300 # 呼叫 claude auth status 換 token 的最短間隔（秒）
MAX_BACKOFF=1800     # 連續失敗時的最長等待（秒）
REFRESH_429_WAIT=1800  # 換 token 端點回 429 時的等待（秒）
LOGIN_POLL=60        # 需要重新登入時，多久檢查一次憑證檔（只讀本機檔案）
USAGE_URL='https://api.anthropic.com/api/oauth/usage'
TOKEN_URL='https://platform.claude.com/v1/oauth/token'   # 與 Claude Code 相同
CLIENT_ID='9d1c250a-e61b-44d9-88ed-5944d1962f5e'          # Claude Code 的 OAuth client id
REFRESH_UA='axios/1.8.4'                                   # 與 Claude Code 換 token 時的 UA 相同
MODEL_ROWS=3         # 每週模型額度最多顯示幾列
WIN_W=380; WIN_H=470


def claude_dir():
    custom=os.getenv('CLAUDE_CONFIG_DIR')
    return Path(custom) if custom else Path.home()/'.claude'


def read_credentials():
    path=claude_dir()/'.credentials.json'
    if not path.exists():
        raise RuntimeError('找不到 .credentials.json，請先執行 claude 並登入 Claude 帳號。')
    try: data=json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError): raise RuntimeError('無法讀取 .credentials.json。')
    oauth=data.get('claudeAiOauth') if isinstance(data,dict) else None
    if isinstance(oauth,dict) and not oauth.get('accessToken') and (oauth.get('loginEnded') or login_expired(oauth)):
        # 登入有硬性期限（refreshTokenExpiresAt），到期後 Claude Code 會清掉 token，只能重新登入
        raise NeedLogin('登入期限已到，請在終端機執行 claude auth login 重新登入')
    if not isinstance(oauth,dict) or not oauth.get('accessToken'):
        raise NeedLogin('沒有登入資訊，請在終端機執行 claude auth login')
    return oauth


class NeedLogin(RuntimeError): pass


def login_expired(oauth):
    exp=oauth.get('refreshTokenExpiresAt')
    return isinstance(exp,(int,float)) and exp/1000<=time.time()


def claude_exe():
    return shutil.which('claude.cmd') or shutil.which('claude') or shutil.which('claude.exe')


def run_claude(*args,timeout=30):
    exe=claude_exe()
    if not exe: return None
    flags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0
    try: return subprocess.run([exe,*args],capture_output=True,text=True,timeout=timeout,creationflags=flags).stdout
    except (OSError,subprocess.SubprocessError): return None


_UA=None
def user_agent():
    global _UA
    if _UA: return _UA
    _UA='claude-code/2.1.0'
    out=(run_claude('--version',timeout=10) or '').strip()
    ver=out.split()[0] if out else ''
    if ver[:1].isdigit(): _UA=f'claude-code/{ver}'
    return _UA


def token_expired(oauth,margin=120):
    exp=oauth.get('expiresAt')
    return isinstance(exp,(int,float)) and exp/1000<=time.time()+margin


def oauth_refresh(oauth):
    """用 refresh token 換新 access token，並寫回 .credentials.json（與 Claude Code 相同流程，不消耗額度）。"""
    rt=oauth.get('refreshToken')
    if not rt: return False
    body={'grant_type':'refresh_token','refresh_token':rt,'client_id':CLIENT_ID}
    if isinstance(oauth.get('scopes'),list) and oauth['scopes']: body['scope']=' '.join(oauth['scopes'])
    req=urllib.request.Request(TOKEN_URL,data=json.dumps(body).encode(),method='POST',headers={
        # Claude Code 換 token 時不設 UA（axios 預設值）；用 claude-code/x 的 UA 會一直被 429
        'Content-Type':'application/json','Accept':'application/json','User-Agent':REFRESH_UA})
    global _refresh_block_until
    try:
        with urllib.request.urlopen(req,timeout=20) as resp: tok=json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        if e.code==429:  # 換 token 的端點也會限速，且不給 Retry-After；等久一點
            try: wait=int(e.headers.get('Retry-After') or 0)
            except ValueError: wait=0
            _refresh_block_until=time.time()+max(wait,REFRESH_429_WAIT)
        return False
    except (urllib.error.URLError,TimeoutError,OSError,ValueError): return False
    if not isinstance(tok,dict) or not tok.get('access_token'): return False
    path=claude_dir()/'.credentials.json'
    try: data=json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError): return False
    cur=data.get('claudeAiOauth') or {}
    if cur.get('refreshToken')!=rt and not token_expired(cur):
        return True  # Claude Code 剛好已經自己換過了，用它的
    cur['accessToken']=tok['access_token']
    if tok.get('refresh_token'): cur['refreshToken']=tok['refresh_token']
    if isinstance(tok.get('expires_in'),(int,float)): cur['expiresAt']=int((time.time()+tok['expires_in'])*1000)
    data['claudeAiOauth']=cur
    tmp=path.with_name(path.name+'.tray.tmp')
    try:
        tmp.write_text(json.dumps(data),encoding='utf-8'); os.replace(tmp,path)
    except OSError: return False
    return True


_last_refresh=0;_refresh_block_until=0;_refresh_fail_since=0
def refresh_token():
    """token 過期時換新；先直接走 OAuth refresh，失敗再請 Claude Code CLI 試試。"""
    global _last_refresh,_refresh_fail_since
    now=time.time()
    if now-_last_refresh<REFRESH_COOLDOWN or now<_refresh_block_until: return False
    _last_refresh=now
    try: oauth=read_credentials()
    except RuntimeError: return False
    if oauth_refresh(oauth): _refresh_fail_since=0; return True
    if not _refresh_fail_since: _refresh_fail_since=now
    if time.time()<_refresh_block_until: return False  # 被限速時 CLI 也一樣會失敗
    run_claude('auth','status')
    try: return not token_expired(read_credentials())
    except RuntimeError: return False


class RateLimited(RuntimeError):
    def __init__(self,msg,retry): super().__init__(msg); self.retry=retry


def read_live():
    oauth=read_credentials()
    # token 過期時端點常回 429 而不是 401，必須先換新 token，否則會永遠卡在 429
    if token_expired(oauth):  # 快過期（2 分鐘內）就先換
        refresh_token(); oauth=read_credentials()
        if token_expired(oauth,margin=0):
            # 換不到新 token：別再用過期 token 打用量端點（只會被 429 更久）
            if time.time()<_refresh_block_until:
                wait=int(_refresh_block_until-time.time())+5
                if time.time()-_refresh_fail_since>3600:
                    raise RateLimited('token 換不到新的，請執行 claude auth login',wait)
                raise RateLimited('token 過期，換新被限速',wait)
            raise RuntimeError('登入已過期，請在終端機執行 claude auth login')
    try: return fetch_usage(oauth)
    except Expired:
        if refresh_token(): return fetch_usage(read_credentials())
        if time.time()<_refresh_block_until:
            raise RateLimited('token 過期，換新被限速，稍後自動重試',int(_refresh_block_until-time.time())+5)
        raise RuntimeError('登入已過期，請在終端機執行 claude auth login')


class Expired(RuntimeError): pass


def fetch_usage(oauth):
    req=urllib.request.Request(USAGE_URL,headers={
        'Authorization':'Bearer '+oauth['accessToken'],
        'anthropic-beta':'oauth-2025-04-20',
        'Accept':'application/json',
        'User-Agent':user_agent()})
    try:
        with urllib.request.urlopen(req,timeout=15) as resp:
            data=json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        if e.code==401: raise Expired('401')
        if e.code==429:
            try: retry=int(e.headers.get('Retry-After') or 0)
            except ValueError: retry=0
            # 沒給 Retry-After 時回傳 0，由呼叫端做指數退避
            raise RateLimited('查詢過於頻繁（429）',min(retry,3600))
        raise RuntimeError(f'HTTP {e.code}')
    except (urllib.error.URLError,TimeoutError,OSError):
        raise RuntimeError('無法連線到 api.anthropic.com。')
    except ValueError:
        raise RuntimeError('回傳資料格式不正確。')
    if not isinstance(data,dict): raise RuntimeError('回傳資料格式不正確。')
    data['_plan']=oauth.get('subscriptionType')
    exp=oauth.get('refreshTokenExpiresAt')
    data['_login_exp']=exp/1000 if isinstance(exp,(int,float)) else None
    return data


def iso_ts(value):
    if not isinstance(value,str) or not value: return None
    try:
        d=dt.datetime.fromisoformat(value.replace('Z','+00:00'))
        if d.tzinfo is None: d=d.replace(tzinfo=dt.timezone.utc)
        return d.timestamp()
    except ValueError: return None


def window(raw):
    if not isinstance(raw,dict): return None
    used=raw.get('utilization_precise')
    if isinstance(used,bool) or not isinstance(used,(int,float)): used=raw.get('utilization')
    if isinstance(used,bool) or not isinstance(used,(int,float)): return None
    return {'used':float(used),'reset':iso_ts(raw.get('resets_at'))}


def parse_data(data):
    five=window(data.get('five_hour'))
    week=window(data.get('seven_day'))
    models=[]
    # 舊格式：頂層 seven_day_<模型> 欄位
    for key,val in data.items():
        if key.startswith('seven_day_') and key not in ('seven_day_oauth_apps',):
            w=window(val)
            if w: models.append((key[len('seven_day_'):].replace('_',' ').title(),w))
    # 新格式：limits 陣列中有 scope.model 的限制
    names={n.lower() for n,_ in models}
    for lim in data.get('limits') or []:
        if not isinstance(lim,dict): continue
        model=((lim.get('scope') or {}).get('model') or {}) if isinstance(lim.get('scope'),dict) else {}
        name=model.get('display_name') if isinstance(model,dict) else None
        pct=lim.get('percent')
        if not name or name.lower() in names or not isinstance(pct,(int,float)): continue
        models.append((name,{'used':float(pct),'reset':iso_ts(lim.get('resets_at'))})); names.add(name.lower())
    models.sort(key=lambda m:-m[1]['used'])
    extra=data.get('extra_usage')
    if isinstance(extra,dict):
        scale=10**(extra.get('decimal_places') if isinstance(extra.get('decimal_places'),int) else 2)
        num=lambda k:extra.get(k)/scale if isinstance(extra.get(k),(int,float)) else None
        extra={'enabled':bool(extra.get('is_enabled')),'used':num('used_credits'),'limit':num('monthly_limit'),
               'util':extra.get('utilization') if isinstance(extra.get('utilization'),(int,float)) else None}
    else: extra=None
    return {'five':five,'week':week,'models':models[:MODEL_ROWS],'extra':extra,'plan':data.get('_plan'),
            'login_exp':data.get('_login_exp'),'at':time.time()}


def time_left(timestamp):
    if timestamp is None:return '未提供'
    seconds=max(0,int(timestamp-time.time()))
    days,rest=divmod(seconds,86400);hours,rest=divmod(rest,3600);minutes,secs=divmod(rest,60)
    return (f'{days}天 ' if days else '')+f'{hours:02}:{minutes:02}:{secs:02}'


def local_date(timestamp):
    if timestamp is None:return '未提供'
    return dt.datetime.fromtimestamp(timestamp).strftime('%m/%d %H:%M')


def level_color(used):
    return RED if used>=90 else AMBER if used>=75 else GREEN


def icon_image(used=None):
    im=Image.new('RGBA',(64,64),(0,0,0,0)); d=ImageDraw.Draw(im)
    ring=ACCENT if used is None else level_color(used)
    d.rounded_rectangle((3,3,60,60),radius=16,fill=BG,outline=ring,width=3)
    for i in range(8):  # 放射狀星芒
        a=math.pi*i/4
        d.line((32+6*math.cos(a),32+6*math.sin(a),32+20*math.cos(a),32+20*math.sin(a)),fill=ACCENT,width=5)
    return im


class App:
    def __init__(self):
        self.root=tk.Tk();self.root.withdraw();self.root.title(APP)
        self.root.configure(bg=BG);self.root.resizable(False,False)
        self.root.overrideredirect(True);self.root.attributes('-topmost',True)
        self.root.geometry(f'{WIN_W}x{WIN_H}')
        self.visible=False;self.data=None;self.error=None;self.busy=False
        self.messages=queue.Queue();self.last_update=0;self.next_due=0
        self.fails=0;self.limited=False;self.icon_level=None
        self.make_ui()
        self.root.bind('<Escape>',lambda _:self.hide())
        self.icon=pystray.Icon('claude-usage-tray',icon_image(),APP,menu=pystray.Menu(
            pystray.MenuItem('顯示／隱藏',lambda *_:self.root.after(0,self.toggle),default=True),
            pystray.MenuItem('立即更新',lambda *_:self.root.after(0,lambda:self.refresh(manual=True))),
            pystray.MenuItem('結束',lambda *_:self.root.after(0,self.quit))))
        threading.Thread(target=self.icon.run,daemon=True).start()
        self.root.after(250,self.tick);self.refresh()

    def bar_block(self,title):
        frame=tk.Frame(self.root,bg=PANEL,padx=12,pady=10);frame.pack(fill='x',padx=14,pady=(9,0))
        line=tk.Frame(frame,bg=PANEL);line.pack(fill='x')
        tk.Label(line,text=title,fg=FG,bg=PANEL,font=('Segoe UI',11,'bold')).pack(side='left')
        val=tk.Label(line,text='--',fg=FG,bg=PANEL,font=('Segoe UI',11,'bold'));val.pack(side='right')
        canvas=tk.Canvas(frame,height=9,bg='#44403c',highlightthickness=0);canvas.pack(fill='x',pady=(8,5))
        countdown=tk.Label(frame,text='重置倒數：--',fg=MUTED,bg=PANEL,anchor='w',font=('Segoe UI',9));countdown.pack(fill='x')
        return val,canvas,countdown

    def make_ui(self):
        top=tk.Frame(self.root,bg=BG);top.pack(fill='x',padx=18,pady=(14,7))
        tk.Label(top,text='CLAUDE  USAGE',fg=FG,bg=BG,font=('Segoe UI',15,'bold')).pack(side='left')
        tk.Button(top,text='✕',fg=MUTED,bg=BG,activebackground=BG,bd=0,command=self.hide,font=('Segoe UI',12)).pack(side='right')
        self.status=tk.Label(self.root,text='正在查詢…',fg=MUTED,bg=BG,font=('Segoe UI',9),anchor='w',
                             justify='left',wraplength=WIN_W-36)
        self.status.pack(fill='x',padx=18)
        self.blocks=[self.bar_block('5 小時額度'),self.bar_block('每週額度（全部模型）')]
        # 各模型的每週額度
        mframe=tk.Frame(self.root,bg=PANEL,padx=12,pady=8);mframe.pack(fill='x',padx=14,pady=(9,0))
        tk.Label(mframe,text='各模型每週額度',fg=FG,bg=PANEL,anchor='w',font=('Segoe UI',10,'bold')).pack(fill='x')
        self.model_rows=[]
        for _ in range(MODEL_ROWS):
            row=tk.Frame(mframe,bg=PANEL);row.pack(fill='x',pady=(5,0))
            name=tk.Label(row,text='',fg=FG,bg=PANEL,width=8,anchor='w',font=('Segoe UI',9));name.pack(side='left')
            canvas=tk.Canvas(row,height=7,width=95,bg='#44403c',highlightthickness=0);canvas.pack(side='left',padx=(4,8))
            val=tk.Label(row,text='',fg=MUTED,bg=PANEL,anchor='e',font=('Segoe UI',9));val.pack(side='right')
            self.model_rows.append((row,name,canvas,val))
        self.model_empty=tk.Label(mframe,text='此方案未提供個別模型額度',fg=MUTED,bg=PANEL,anchor='w',font=('Segoe UI',9))
        bottom=tk.Frame(self.root,bg=PANEL,padx=12,pady=10);bottom.pack(fill='x',padx=14,pady=(9,0))
        self.extra_label=tk.Label(bottom,text='額外用量：--',fg=FG,bg=PANEL,anchor='w',font=('Segoe UI',10,'bold'))
        self.extra_label.pack(fill='x')
        self.extra_detail=tk.Label(bottom,text='',fg=MUTED,bg=PANEL,anchor='w',font=('Segoe UI',9));self.extra_detail.pack(fill='x',pady=(4,0))
        foot=tk.Frame(self.root,bg=BG);foot.pack(fill='x',padx=17,pady=(9,0))
        self.updated=tk.Label(foot,text='尚未更新',fg=MUTED,bg=BG,font=('Segoe UI',8));self.updated.pack(side='left')
        tk.Button(foot,text='重新整理',fg=ACCENT,bg=BG,activeforeground=FG,activebackground=BG,bd=0,font=('Segoe UI',9),
                  command=lambda:self.refresh(manual=True)).pack(side='right')

    def position(self):
        self.root.update_idletasks()
        sw=self.root.winfo_screenwidth();sh=self.root.winfo_screenheight()
        self.root.geometry(f'{WIN_W}x{WIN_H}+{max(0,sw-WIN_W-18)}+{max(0,sh-WIN_H-65)}')

    def toggle(self):
        if self.visible:self.hide()
        else:
            self.position();self.root.deiconify();self.root.lift();self.visible=True
    def hide(self):self.visible=False;self.root.withdraw()
    def quit(self):
        try:self.icon.stop()
        except Exception:pass
        self.root.destroy()

    def refresh(self,manual=False):
        if self.busy:return
        now=time.time()
        if manual and self.limited and now<self.next_due:
            # 429 期間手動重試只會延長封鎖
            self.status.config(text=f"被限速中，{dt.datetime.fromtimestamp(self.next_due):%H:%M} 後自動重試",fg=AMBER);return
        if manual and now-self.last_update<MIN_MANUAL:
            self.status.config(text=f'請稍候 {int(MIN_MANUAL-(now-self.last_update))} 秒再更新（避免 429）',fg=AMBER);return
        self.busy=True;self.status.config(text='正在向 Anthropic 查詢…',fg=MUTED)
        def worker():
            try:self.messages.put(('ok',parse_data(read_live()),0))
            except RateLimited as exc:self.messages.put(('limited',str(exc),exc.retry))
            except NeedLogin as exc:self.messages.put(('login',str(exc),LOGIN_POLL))  # 只讀本機檔案，可以常檢查
            except Exception as exc:self.messages.put(('error',str(exc),0))
        threading.Thread(target=worker,daemon=True).start()

    def tick(self):
        try:
            while True:
                kind,payload,retry=self.messages.get_nowait();self.busy=False
                self.last_update=time.time()
                if kind=='ok':
                    self.data=payload;self.error=None;self.fails=0;self.limited=False;wait=REFRESH
                else:
                    self.error=payload;self.limited=kind=='limited'
                    if kind!='login':self.fails+=1
                    wait=retry or min(MAX_BACKOFF,REFRESH*2**(self.fails-1))  # 指數退避
                self.next_due=self.last_update+wait
        except queue.Empty:pass
        if self.data:self.render()
        if self.error and not self.busy:
            when=dt.datetime.fromtimestamp(self.next_due).strftime('%H:%M')
            if self.error.startswith(('登入期限','沒有登入')):self.status.config(text=self.error+'（登入後會自動恢復）',fg=RED)
            elif self.data:self.status.config(text=f'更新失敗：{self.error}（{when} 重試）',fg=AMBER)
            else:self.status.config(text=f'讀取失敗：{self.error}（{when} 重試）',fg=RED)
        if time.time()>=self.next_due and not self.busy:self.refresh()
        self.root.after(1000,self.tick)

    def draw_bar(self,canvas,used,color,height):
        canvas.update_idletasks();canvas.delete('all');width=max(1,canvas.winfo_width())
        if used is not None:canvas.create_rectangle(0,0,width*min(100,used)/100,height,fill=color,outline='')

    def render(self):
        d=self.data
        if not self.error:
            le=d.get('login_exp')
            if le and le-time.time()<86400:  # 登入期限快到了，提早提醒
                self.status.config(text=f"登入將於 {local_date(le)} 到期，到期後需執行 claude auth login",fg=AMBER)
            else:
                self.status.config(text=f"● 已連線  |  {str(d.get('plan') or 'Claude').upper()}  |  每 {REFRESH//60} 分鐘更新",fg=GREEN)
        for w,(val,canvas,countdown) in zip((d['five'],d['week']),self.blocks):
            if w is None:
                val.config(text='無法取得',fg=MUTED);countdown.config(text='重置倒數：未提供');self.draw_bar(canvas,None,MUTED,9);continue
            if w['reset'] and w['reset']<=time.time():
                # 舊資料的重置時間已過，數字已不正確
                val.config(text='已重置',fg=MUTED);self.draw_bar(canvas,None,MUTED,9)
                countdown.config(text=f"已於 {local_date(w['reset'])} 重置，等待新資料");continue
            used=max(0.0,min(100.0,w['used']));color=level_color(used)
            val.config(text=f'剩餘 {100-round(used)}%',fg=color)
            countdown.config(text=f"重置倒數：{time_left(w['reset'])}（{local_date(w['reset'])}）" if w['reset'] else '重置倒數：尚未開始計算')
            self.draw_bar(canvas,used,color,9)
        models=d['models']
        if models:self.model_empty.pack_forget()
        else:self.model_empty.pack(fill='x',pady=(4,0))
        for i,(row,name,canvas,val) in enumerate(self.model_rows):
            if i<len(models):
                n,w=models[i];used=max(0.0,min(100.0,w['used']))
                row.pack(fill='x',pady=(5,0));name.config(text=n)
                val.config(text=f"剩 {100-round(used)}%  ·  {local_date(w['reset']) if w['reset'] else '未開始'}",fg=level_color(used))
                self.draw_bar(canvas,used,level_color(used),7)
            else:row.pack_forget()
        e=d['extra']
        if e is None:
            self.extra_label.config(text='額外用量：未提供');self.extra_detail.config(text='')
        elif not e['enabled']:
            self.extra_label.config(text='額外用量：未啟用');self.extra_detail.config(text='超過額度後會直接等待重置')
        else:
            self.extra_label.config(text='額外用量：已啟用')
            if e['used'] is not None and e['limit'] is not None:
                self.extra_detail.config(text=f"本月已用 ${e['used']:.2f} / 上限 ${e['limit']:.2f}")
            elif e['util'] is not None:self.extra_detail.config(text=f"本月已用 {e['util']:.0f}%")
            else:self.extra_detail.config(text='後端未提供金額明細')
        at=dt.datetime.fromtimestamp(d['at']);age=time.time()-d['at']
        stamp=at.strftime('%H:%M:%S') if at.date()==dt.date.today() else at.strftime('%m/%d %H:%M')
        stale=age>2*REFRESH+60
        self.updated.config(text='更新時間：'+stamp+(f'（{int(age//3600)}小時{int(age%3600//60)}分前）' if stale else ''),
                            fg=AMBER if stale else MUTED)
        five=d['five']
        live=five and not (five['reset'] and five['reset']<=time.time())
        level=None if not live or stale else (2 if five['used']>=90 else 1 if five['used']>=75 else 0)
        title=f"{APP}\n5 小時剩 {100-round(five['used'])}%" if live else APP
        if stale: title+='（舊資料）'
        if self.icon.title!=title:self.icon.title=title
        if level!=self.icon_level:
            self.icon_level=level
            self.icon.icon=icon_image(None if level is None else five['used'])


if __name__=='__main__':
    if os.name!='nt':print('此程式設計供 Windows 使用。');sys.exit(1)
    App().root.mainloop()
