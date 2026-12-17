importScripts('rules.js');
let serial = Promise.resolve();
function enqueue(fn) {
  const task = serial.then(fn);
  serial = task.catch(() => {});
  return task;
}
async function installation() {
  const {instanceId} = await chrome.storage.local.get('instanceId');
  if (instanceId) return instanceId;
  const id = crypto.randomUUID();
  await chrome.storage.local.set({instanceId:id});
  return id;
}
async function request(endpoint, token, path, data) {
  const response = await fetch(endpoint + path, {
    method:'POST', headers:{'Content-Type':'application/json', Authorization:'Bearer '+token},
    body:JSON.stringify(data), signal:AbortSignal.timeout(10000), redirect:'error', credentials:'omit'
  });
  const result = await response.json();
  if (!response.ok) {const error=Error(result.error || 'API: '+response.status);error.status=response.status;throw error;}
  return result;
}
async function heartbeat(endpoint, token, persist=true) {
  const info = await request(endpoint, token, '/api/heartbeat',
    {instance_id:await installation(), version:chrome.runtime.getManifest().version});
  if(persist)await chrome.storage.local.set({deviceId:info.id, deviceName:info.name, deviceGroup:info.group_name});
  return info;
}
async function policyFor(endpoint,token,force=false) {
  const bytes=new TextEncoder().encode(endpoint+'|'+token);
  const key=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),b=>b.toString(16).padStart(2,'0')).join('');
  const {blockingPolicy:cache}=await chrome.storage.local.get('blockingPolicy');
  const age=cache ? Date.now()-cache.fetchedAt : Infinity;
  if(!force&&cache?.key===key&&age>=0&&age<60000)return cache.policy;
  try {
    const policy=await request(endpoint,token,'/api/policy',{instance_id:await installation(),version:chrome.runtime.getManifest().version});
    // Validate even an empty policy before caching it.
    WalleeRules.evaluate(policy,'policy validation');
    await chrome.storage.local.set({blockingPolicy:{key,policy,fetchedAt:Date.now()}});
    return policy;
  } catch(error) {
    if(!error.status&&cache?.key===key&&age>=0&&age<300000)return cache.policy;
    throw Error(error.status ? 'Nie można pobrać polityki: '+error.message : 'Brak aktualnej polityki. Połącz z kolektorem i spróbuj ponownie.');
  }
}
async function preflight(message) {
  const config=await chrome.storage.local.get(['endpoint','token','blockingEnabled','enabled']);
  if(config.blockingEnabled===false)return {decision:'disabled',matches:[]};
  if(!config.endpoint||!config.token)throw Error('Skonfiguruj token endpointu w ustawieniach WalleeGuard.');
  const policy=await policyFor(config.endpoint,config.token);
  const verdict=WalleeRules.evaluate(policy,message.event.prompt,message.secretBeforeMask===true);
  if(config.enabled) {
    enqueue(async()=>{
      const {queue=[]}=await chrome.storage.local.get('queue');
      if(queue.length>=100)throw Error('Kolejka pełna — decyzja ochrony nie została zapisana w logach.');
      const prompt=message.secretBeforeMask===true ? WalleeRules.redacted : WalleeRules.safePrompt(message.event.prompt);
      queue.push({...message.event,prompt,action:verdict.decision==='block'?'blocked':'allowed'});
      await chrome.storage.local.set({queue});await flush();
    }).catch(e=>chrome.storage.local.set({lastError:e.message}));
  }
  return verdict;
}
async function flush() {
  const {endpoint, token, queue = []} = await chrome.storage.local.get(['endpoint','token','queue']);
  if (!endpoint || !token) return;
  try {
    const info = await heartbeat(endpoint, token);
    const pending = [...queue];
    while (pending.length) {
      await request(endpoint, token, '/api/events', {...pending[0], prompt:WalleeRules.safePrompt(pending[0].prompt), endpoint_id:info.id,
        instance_id:await installation(), version:chrome.runtime.getManifest().version});
      pending.shift();
      await chrome.storage.local.set({queue:pending,lastError:'',lastSuccess:new Date().toISOString()});
    }
    await chrome.storage.local.set({lastError:''});
  } catch(e) { await chrome.storage.local.set({lastError:e.message || 'Brak połączenia z kolektorem'}); }
}
chrome.runtime.onMessage.addListener((message, sender, reply) => {
  let task;
  const expected = {'chatgpt.com':'chatgpt','claude.ai':'claude','gemini.google.com':'gemini'};
  let host; try {host=new URL(sender.url).hostname;} catch {return;}
  const trustedContent=!!sender.tab&&expected[host]===message.event?.provider;
  if(message.type==='preflight'&&trustedContent) {
    if(typeof message.event.id!=='string'||typeof message.event.prompt!=='string')return;
    preflight(message).then(result=>reply({ok:true,result})).catch(e=>reply({ok:false,error:e.message}));
    return true;
  }
  if(message.type==='openSettings'&&sender.tab&&expected[host]){chrome.runtime.openOptionsPage();reply({ok:true});return;}
  const settingsPage = sender.url === chrome.runtime.getURL('options.html');
  if (settingsPage && message.type === 'configure') {
    task = async () => {
      const config = message.config;
      const url = new URL(config.endpoint);
      if (url.origin !== config.endpoint || (url.protocol !== 'https:' &&
          !(url.protocol === 'http:' && ['localhost','127.0.0.1'].includes(url.hostname)))) throw Error('Nieprawidłowy adres kolektora');
      if (typeof config.token !== 'string' || config.token.length < 32) throw Error('Nieprawidłowy token endpointu');
      const old = await chrome.storage.local.get(['endpoint','token','queue']);
      if ((old.endpoint !== config.endpoint || old.token !== config.token) && old.queue?.length)
        throw Error('Przed zmianą serwera lub tokena wyślij albo usuń oczekujące prompty.');
      const info = await heartbeat(config.endpoint, config.token, false);
      if(config.blockingEnabled!==false)await policyFor(config.endpoint,config.token,true);
      await chrome.storage.local.set({endpoint:config.endpoint,token:config.token,enabled:!!config.enabled,blockingEnabled:config.blockingEnabled!==false,deviceId:info.id,deviceName:info.name,deviceGroup:info.group_name,lastError:''});
      return info;
    };
  } else if(settingsPage && message.type==='disableBlocking') {
    task=()=>chrome.storage.local.set({blockingEnabled:false});
  } else if (settingsPage && message.type === 'clearQueue') {
    task = () => chrome.storage.local.set({queue:[]});
  } else if (message.type === 'capture') {
    const expected = {'chatgpt.com':'chatgpt','claude.ai':'claude','gemini.google.com':'gemini'};
    let host; try { host = new URL(sender.url).hostname; } catch { return; }
    if (!sender.tab || expected[host] !== message.event?.provider) return;
    task = async () => {
      const {enabled,queue=[]} = await chrome.storage.local.get(['enabled','queue']);
      if (!enabled || typeof message.event.prompt !== 'string' || !message.event.prompt.trim() ||
          message.event.prompt.length > 100000 || typeof message.event.id !== 'string') return;
      if (queue.length >= 100) throw Error('Kolejka pełna (100). Nowy prompt nie został zapisany.');
      queue.push({id:message.event.id,provider:message.event.provider,prompt:WalleeRules.safePrompt(message.event.prompt)});
      await chrome.storage.local.set({queue});
      await flush();
    };
  } else { return; }
  enqueue(task).then(result => reply({ok:true,result})).catch(async e => {
    await chrome.storage.local.set({lastError:e.message}); reply({ok:false,error:e.message});
  });
  return true;
});
chrome.alarms.create('retry', {periodInMinutes:1});
chrome.alarms.onAlarm.addListener(() => enqueue(flush));
chrome.runtime.onStartup.addListener(() => enqueue(flush));
chrome.action.onClicked.addListener(() => chrome.runtime.openOptionsPage());
