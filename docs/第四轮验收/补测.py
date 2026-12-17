import asyncio,json,sys
from pathlib import Path
from playwright.async_api import async_playwright
root=Path(__file__).resolve().parent; html=Path(sys.argv[1] if len(sys.argv)>1 else root/'preview.html').read_text();out=root/'截图';out.mkdir(exist_ok=True)
entries=[('站点',''),('大家的记录',''),('所有人全景',''),('谁等谁',''),('实时搜查',''),('三省六部',''),('数据仪表盘',''),('奖惩榜','看板'),('愿景导图','看板'),('平台','看板'),('验收与争议','看板'),('以前的情况','看板'),('费用','看板'),('任务模板','产出'),('日报','产出'),('历史搜索','产出'),('日志','产出'),('记忆时间线','记忆与技能'),('技能库','记忆与技能'),('评测榜','记忆与技能'),('记忆审计','记忆与技能'),('飞书提问','接入与文件'),('浏览器','接入与文件'),('ACP 接入','接入与文件'),('文件','接入与文件'),('事件流','接入与文件'),('远程直连','接入与文件'),('设置',''),('首页','nav'),('沟通','nav'),('任务','nav'),('动态','nav'),('更多','nav')]
async def main():
 async with async_playwright() as p:
  b=await p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox','--disable-dev-shm-usage']); sem=asyncio.Semaphore(2)
  async def one(i,label,group):
   async with sem:
    pg=await b.new_page(viewport={'width':390,'height':844},device_scale_factor=1,is_mobile=True,has_touch=True); pg.set_default_timeout(6000); errs=[];pg.on('pageerror',lambda e:errs.append(str(e)));r={'page':label,'group':group}
    async def click(n): await pg.get_by_role('button',name=n,exact=True).filter(visible=True).first.click(timeout=6000)
    try:
     await pg.set_content(html,wait_until='domcontentloaded',timeout=10000); await pg.wait_for_timeout(120)
     nav=pg.get_by_role('navigation',name='主导航');
     if group=='nav':
      if label!='首页':await nav.get_by_role('button',name=label,exact=True).click()
     else:
      await nav.get_by_role('button',name='更多',exact=True).click()
      if group:await click('点开看'+group)
      await click('打开'+label)
     await pg.wait_for_timeout(120)
     r.update(await pg.evaluate('''()=>({title:document.querySelector('.wx-page-title h1')?.textContent||'',width:document.documentElement.scrollWidth,main:!!document.querySelector('main'),buttons:[...document.querySelectorAll('main button')].filter(e=>e.getBoundingClientRect().height>65).map(e=>({text:e.textContent.trim().slice(0,45),h:Math.round(e.getBoundingClientRect().height)})).slice(0,15),folds:document.querySelectorAll('main details').length})'''))
     await pg.screenshot(path=str(out/f'{i:02d}_{label}.png'),timeout=4000,animations='disabled');r['status']='FAIL' if errs or not r['main'] else 'PASS'
    except Exception as e:r.update(status='FAIL',error=str(e)[:300])
    r['errors']=errs;await pg.close(); print(i,label,r['status'],flush=True);(root/f'result_{i:02d}.json').write_text(json.dumps(r,ensure_ascii=False,indent=2));return r
  res=await asyncio.gather(*(one(i,*v) for i,v in enumerate(entries) if i in {3,4,5,18,24,25,27,22}));await b.close();(root/'recheck.json').write_text(json.dumps(res,ensure_ascii=False,indent=2));print('DONE',len(res),sum(x['status']=='PASS' for x in res),flush=True)
asyncio.run(main())
