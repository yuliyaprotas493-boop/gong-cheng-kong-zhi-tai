from playwright.sync_api import sync_playwright
from pathlib import Path
import json,re
out=Path(__file__).resolve().parent;out.mkdir(exist_ok=True)
html=(out.parent.parent/'预览-直接打开.html').read_text(); results=[]
with sync_playwright() as p:
 b=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox','--disable-dev-shm-usage']);pg=b.new_page(viewport={'width':390,'height':844},device_scale_factor=1,is_mobile=True,has_touch=True);pg.set_default_timeout(2500);errs=[];pg.on('pageerror',lambda e:errs.append(str(e)))
 def reset():
  pg.goto('about:blank');pg.set_content(html,wait_until='domcontentloaded',timeout=10000);pg.wait_for_timeout(220)
 def click(n):pg.get_by_role('button',name=n,exact=True).filter(visible=True).first.click();pg.wait_for_timeout(100)
 def nav(n):pg.get_by_role('navigation',name='主导航').get_by_role('button',name=n,exact=True).click();pg.wait_for_timeout(100)
 def shot(n):pg.screenshot(path=str(out/f'{n}.png'),timeout=3500,animations='disabled')
 def run(n,fn):
  try:reset();fn();results.append({'test':n,'status':'PASS'})
  except Exception as e:results.append({'test':n,'status':'FAIL','error':str(e)[:500]})
  print(results[-1],flush=True)
 def room():
  pg.locator('button.group-row:visible').first.click();pg.locator('.wx-room .wx-composer textarea').wait_for();pg.wait_for_timeout(100)
 def search():
  name=pg.locator('button.group-row:visible').first.get_attribute('aria-label');click('搜索工作会话');pg.get_by_role('searchbox',name='搜索会话或联系人').fill(name.removeprefix('打开群聊 '));assert pg.get_by_role('button',name=name,exact=True).is_visible();shot('search_group');click(name);assert pg.locator('.wx-room').is_visible()
 def picker():
  click('拉群');item=pg.locator('.wx-picker-person').first;name=item.get_attribute('aria-label').removeprefix('拉进群');pg.get_by_role('searchbox',name='搜索待选成员').fill(name);assert pg.locator('.wx-picker-person').count()>=1;pg.locator('.wx-picker-person').first.click();assert pg.locator('.wx5-picked button').count()==1;assert pg.get_by_role('button',name='确定 (1)',exact=True).is_enabled();shot('picker');pg.locator('.wx5-picked button').first.click();assert pg.get_by_role('button',name='确定 (0)',exact=True).is_disabled();pg.locator('.wx5-picker-head button').first.click();assert not pg.locator('.wx5-picker-head').count()
 def draft():
  name=pg.locator('button.group-row:visible').first.get_attribute('aria-label');room();ta=pg.locator('.wx-room .wx-composer textarea');ta.fill('未发出的草稿');click('回到聊天列表');click(name);assert ta.input_value()=='未发出的草稿';click('聊天设置：成员、群记忆、待办、任务板、交接');assert pg.locator('.wx-composer').is_hidden();click('回到聊天');assert ta.input_value()=='未发出的草稿';shot('draft')
 def replymode():
  name=pg.locator('button.group-row:visible').first.get_attribute('aria-label');room();ta=pg.locator('.wx-room .wx-composer textarea');pg.locator('[aria-label="谁来回"] button').first.click();click('谁来回：几个人轮流回');opts=pg.get_by_role('button',name=re.compile('^选.*回复$'));opts.first.click();opts.first.click();ta.fill('顺序回复草稿');click('回到聊天列表');click(name);assert ta.input_value()=='顺序回复草稿';assert pg.get_by_role('button',name=re.compile('^取消选.*回复$')).count()==2;shot('reply_mode')
 def mention():
  room();ta=pg.locator('.wx-room .wx-composer textarea');ta.fill('@');m=pg.get_by_role('button',name=re.compile(r'^@ ')).first;name=m.get_attribute('aria-label')[2:];ta.fill('@'+name[0]);m=pg.get_by_role('button',name='@ '+name,exact=True);assert m.is_visible();shot('mention');m.click();assert ta.input_value()=='@'+name+' ',repr(ta.input_value());ta.fill('普通测试消息');click('发送');pg.wait_for_timeout(350);assert pg.get_by_text('普通测试消息',exact=True).count()>=1;assert pg.get_by_text('示例回复：收到。示例壳只记本页内存，接真数据后这里是真回复。',exact=True).count()>=1;shot('sent')
 def longpress():
  room();ta=pg.locator('.wx-room .wx-composer textarea');ta.fill('测试长按和引用');click('发送');pg.wait_for_timeout(300);bubble=pg.locator('.chat-bubble').filter(has_text='测试长按和引用').first;bubble.scroll_into_view_if_needed();box=bubble.bounding_box();pg.mouse.move(box['x']+box['width']/2,box['y']+box['height']/2);pg.mouse.down();pg.wait_for_timeout(520);pg.mouse.up();menu=pg.locator('.wx5-message-pop');menu.wait_for();assert menu.bounding_box()['width']<=390;shot('longpress');click('回复');assert not menu.count();assert pg.get_by_role('button',name='取消引用').is_visible();shot('quote');click('取消引用');bubble.click(button='right');click('选择文本');assert pg.get_by_role('button',name='复制选中文字').is_visible();shot('select_text');pg.keyboard.press('Escape');assert not menu.count()
 def records():
  nav('更多');click('打开大家的记录');click('查找聊天记录');pg.get_by_label('搜索记录',exact=True).fill('示例');pg.wait_for_timeout(150);section=pg.locator('section[aria-label="查找聊天记录"]');rows=section.locator('button').filter(has=pg.locator('span.truncate')).filter(has_text='示例');print('record candidate',rows.count(),flush=True);rows.first.click();pg.wait_for_timeout(250);assert not section.count();assert pg.locator('[data-record-id].ring-2').count()==1;shot('record_jump')
 def task_back():
  nav('任务');f=pg.get_by_role('button',name=re.compile('^只看进行中'));f.click();assert f.get_attribute('aria-pressed')=='true';x=pg.locator('.compact-task-trigger').first;x.click();assert pg.locator('.compact-task-body').count()>0;pg.locator('.compact-task-body button').filter(has_text='打开完整页').first.click();click('返回上一页');assert pg.locator('.compact-task-trigger').count()>0;assert f.get_attribute('aria-pressed')=='true';shot('task_back')
 for n,f in [('群聊搜索与进入',search),('建群选人搜索/选择/取消',picker),('房间草稿返回/设置往返',draft),('多人回复模式/成员恢复',replymode),('@输入与选择/删除后发送',mention),('消息菜单/引用/选中文字/Escape',longpress),('聊天记录搜索定位',records),('任务详情返回',task_back)]:run(n,f)
 results.append({'test':'脚本错误','status':'PASS' if not errs else 'FAIL','errors':errs});b.close()
(out/'测试结果.json').write_text(json.dumps(results,ensure_ascii=False,indent=2));print(results[-1],flush=True)
