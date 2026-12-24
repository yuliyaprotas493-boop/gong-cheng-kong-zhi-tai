export function timeoutSignal(ms:number){const c=new AbortController();setTimeout(()=>c.abort(),ms);return c.signal}
export function isAbort(e:unknown){return e instanceof DOMException&&e.name==="AbortError"}

// The server may have processed a write before the connection failed.
export function interruptedResponse(action:string,setUnreachable:(state:boolean)=>void){
  return (error:unknown):never=>{
    setUnreachable(true)
    if(isAbort(error))throw Error("本机控制服务 15 秒没回应，未确认是否已执行，请刷新核对后再决定。")
    throw Error(action==="list"?"连接中断，请检查工作主机后重新连接或刷新。":"连接中断，操作结果未知。请先刷新核对，避免重复提交。")
  }
}
