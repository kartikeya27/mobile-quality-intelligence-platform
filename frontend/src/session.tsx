import React, {useEffect, useRef, useState} from 'react';
import {UserManagement} from './users';
import {ChangePassword} from './passwords';
import {IntelligenceDashboard} from './intelligence';

type User = {id:string; username:string; role:'admin'|'engineer'|'viewer'; sso_managed:boolean};
type Session = {access_token:string; user:User; expires_in:number};
export type AuthFetch = (path:string, init?:RequestInit)=>Promise<Response>;
type Audit = {id:string; actor_id:string; action:string; target_id:string; created_at:string};
const sessionHeaders = {'X-MQI-Session':'1'};

async function sessionRequest(path:string, body?:{username:string;password:string}):Promise<Session|null> {
  const response=await fetch(path,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{...sessionHeaders,...(body?{'Content-Type':'application/json'}:{})},body:body?JSON.stringify(body):undefined});
  if(response.status===401) return null;
  if(response.status===429) throw new Error('Too many sign-in attempts. Try again in a minute.');
  if(!response.ok) throw Error('Authentication service unavailable.');
  const result=await response.json() as Session;
  if(!result.access_token||!result.user||!['admin','engineer','viewer'].includes(result.user.role)) throw Error('Invalid session response.');
  return result;
}

function AuditHistory({request}:{request:AuthFetch}) {
  const [rows,setRows]=useState<Audit[]>([]),[error,setError]=useState(''),[loading,setLoading]=useState(true);
  useEffect(()=>{const controller=new AbortController();request('/api/auth/audit',{signal:controller.signal}).then(async r=>{if(!r.ok)throw Error();return await r.json() as Audit[]}).then(data=>{if(!controller.signal.aborted)setRows(data)}).catch(()=>{if(!controller.signal.aborted)setError('Unable to retrieve audit history.')}).finally(()=>{if(!controller.signal.aborted)setLoading(false)});return()=>controller.abort()},[request]);
  return <section className="panel audit-history"><h2>Security audit history</h2><p>Most recent 100 recorded security events.</p>{loading?<p role="status">Loading audit events…</p>:error?<p role="alert">{error}</p>:rows.length===0?<p>No audit events.</p>:<div className="scroll"><table><thead><tr><th>Action</th><th>Time</th><th>Actor ID</th><th>Target ID</th></tr></thead><tbody>{rows.map(row=><tr key={row.id}><td>{row.action}</td><td>{new Date(row.created_at).toLocaleString()}</td><td>{row.actor_id}</td><td>{row.target_id}</td></tr>)}</tbody></table></div>}</section>
}

export function SessionGate({children}:{children:(request:AuthFetch)=>React.ReactNode}) {
  const [session,setSession]=useState<Session|null>(null),[checking,setChecking]=useState(true),[busy,setBusy]=useState(false),[error,setError]=useState(''),[view,setView]=useState<'quality'|'audit'|'users'|'password'|'intelligence'>('quality');
  const [username,setUsername]=useState(''),[password,setPassword]=useState('');
  const [ssoEnabled,setSsoEnabled]=useState(false);
  useEffect(()=>{const controller=new AbortController();fetch('/api/auth/oidc/config',{cache:'no-store',signal:controller.signal}).then(r=>r.ok?r.json():null).then(v=>{if(!controller.signal.aborted)setSsoEnabled(v?.enabled===true)}).catch(()=>{});return()=>controller.abort()},[]);
  const current=useRef<Session|null>(null),pending=useRef<Promise<Session|null>|null>(null),signingOut=useRef(false);
  const accept=React.useCallback((value:Session|null)=>{current.current=value;setSession(value);if(!value)setView('quality')},[]);
  const refresh=React.useCallback(()=>{
    if(pending.current)return pending.current;
    const job=sessionRequest('/api/auth/refresh').then(value=>{accept(value);return value}).finally(()=>{pending.current=null});
    pending.current=job;return job;
  },[accept]);
  const restore=React.useCallback(async()=>{setChecking(true);setError('');try{await refresh()}catch{setError('Unable to restore the session. Retry or sign in.')}finally{setChecking(false)}},[refresh]);
  useEffect(()=>{void restore()},[restore]);
  const request=React.useCallback<AuthFetch>(async(path,init={})=>{
    if(signingOut.current)throw Error('Signing out');
    const initial=current.current;
    if(!initial)throw Error('Sign in required');
    const send=(value:Session)=>{const headers=new Headers(init.headers);headers.set('Authorization',`Bearer ${value.access_token}`);return fetch(path,{...init,headers,credentials:'same-origin',cache:'no-store'})};
    let response=await send(initial);
    if(response.status===401&&!signingOut.current&&!init.signal?.aborted){
      const updated=current.current&&current.current!==initial?current.current:await refresh();
      if(updated&&!signingOut.current&&!init.signal?.aborted){response=await send(updated);if(response.status===401&&current.current===updated)accept(null)}
    }
    return response;
  },[refresh,accept]);
  async function login(event:React.FormEvent){event.preventDefault();if(busy)return;setBusy(true);setError('');try{const value=await sessionRequest('/api/auth/login',{username,password});if(!value)setError('Invalid username or password.');else accept(value)}catch(e){setError(e instanceof Error && e.message.startsWith('Too many sign-in attempts')?e.message:'Unable to sign in. Try again.')}finally{setPassword('');setBusy(false)}}
  async function logout(){if(busy)return;setBusy(true);setError('');signingOut.current=true;try{
    if(pending.current)await pending.current;
    let value=current.current;
    const send=(s:Session)=>fetch('/api/auth/logout',{method:'POST',headers:{...sessionHeaders,Authorization:`Bearer ${s.access_token}`},credentials:'same-origin',cache:'no-store'});
    if(value){let response=await send(value);if(response.status===401){value=await refresh();if(value)response=await send(value);else {accept(null);return}}if(!response.ok)throw Error();
      const logoutUrl=response.headers.get('X-MQI-Logout-URL');
      if(logoutUrl){accept(null);window.location.assign(logoutUrl);return}}
    accept(null);
  }catch{setError('Logout could not be confirmed. Retry before closing this session.')}finally{signingOut.current=false;setBusy(false)}}
  if(checking)return <main><p role="status">Checking session…</p></main>;
  if(!session)return <main className="signin"><section className="panel"><p className="eyebrow">MOBILE ENGINEERING / SECURE ACCESS</p><h1>Sign in</h1><p>Mobile Quality Intelligence Platform</p><form onSubmit={login}><label htmlFor="mqi-user">Username</label><input id="mqi-user" autoComplete="username" required maxLength={64} value={username} onChange={e=>setUsername(e.target.value)}/><label htmlFor="mqi-password">Password</label><input id="mqi-password" type="password" autoComplete="current-password" required maxLength={256} value={password} onChange={e=>setPassword(e.target.value)}/><button disabled={busy} type="submit">Sign in</button></form>{ssoEnabled&&<p><a href="/api/auth/oidc/start">Sign in with Keycloak</a></p>}{!error&&new URLSearchParams(window.location.search).get('sso')==='failed'&&<p role="alert">Single sign-on could not be completed. Contact your administrator or retry.</p>}{error&&<p role="alert">{error}</p>}<button className="secondary" disabled={busy} onClick={()=>void restore()}>Retry session</button></section></main>;
  return <><nav className="session-nav" aria-label="Account"><div><strong>{session.user.username}</strong><small> · {session.user.role}</small></div><div><button onClick={()=>setView('quality')} aria-pressed={view==='quality'}>Dashboard</button><button onClick={()=>setView('intelligence')} aria-pressed={view==='intelligence'}>Quality intelligence</button>{session.user.role==='admin'&&<button onClick={()=>setView('audit')} aria-pressed={view==='audit'}>Audit history</button>}{session.user.role==='admin'&&<button onClick={()=>setView('users')} aria-pressed={view==='users'}>User management</button>}{session.user.sso_managed===false&&<button onClick={()=>setView('password')} aria-pressed={view==='password'}>Change password</button>}{session.user.sso_managed===true&&<span>Password managed by Keycloak</span>}<button disabled={busy} onClick={()=>void logout()}>Sign out</button></div></nav>{error&&<p className="session-error" role="alert">{error}</p>}{view==='audit'&&session.user.role==='admin'?<main><AuditHistory request={request}/></main>:view==='users'&&session.user.role==='admin'?<main><UserManagement request={request}/></main>:view==='password'&&session.user.sso_managed===false?<main><ChangePassword request={request} onChanged={()=>{accept(null);setError('Password changed. Sign in with your new password.')}}/></main>:view==='intelligence'?<IntelligenceDashboard request={request} canInvestigate={session.user.role==='admin'||session.user.role==='engineer'}/>:children(request)}</>;
}
