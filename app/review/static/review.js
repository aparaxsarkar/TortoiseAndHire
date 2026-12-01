const TOKEN = document.querySelector('meta[name="review-token"]').content;
function toast(msg){const t=document.getElementById('toast');t.textContent=msg;
t.classList.add('on');clearTimeout(t._h);t._h=setTimeout(()=>t.classList.remove('on'),1800);}
async function send(path, body){
  let r;
  try{
    r = await fetch(path,{method:'POST',headers:{'Content-Type':'application/json',
      'X-Review-Token':TOKEN},body:JSON.stringify(body||{})});
  }catch(err){
    toast('Not saved - the review page is not running. Start make review, then try again.');
    throw err;
  }
  if(!r.ok){let m='failed';try{m=(await r.json()).detail||m}catch(e){} toast(m); throw new Error(m);}
}
let undoAction=null, undoTimer=null;
function offerUndo(msg, action){
  const u=document.getElementById('undo');
  u.querySelector('span').textContent=msg; undoAction=action;
  u.classList.add('on'); clearTimeout(undoTimer);
  undoTimer=setTimeout(()=>{u.classList.remove('on'); undoAction=null;},10000);
}
document.querySelector('#undo button').addEventListener('click', async ()=>{
  const action=undoAction; undoAction=null; clearTimeout(undoTimer);
  document.getElementById('undo').classList.remove('on');
  if(action){ try{ await action(); toast('Undone'); }catch(err){} }
});
function words(s){return (s.trim().match(/\S+/g)||[]).length}
document.querySelectorAll('textarea').forEach(ta=>{
  const c=ta.closest('.answer').querySelector('.wc');
  const upd=()=>{c.textContent=words(ta.value)+' words · '+ta.value.length+' chars'};
  ta.addEventListener('input',()=>{upd();ta.closest('.answer').querySelector('.state').textContent='edited, not saved'});
  upd();
});
document.addEventListener('click', async e=>{
  const b=e.target.closest('button[data-act]'); if(!b) return;
  const act=b.dataset.act, ans=b.closest('.answer'), card=b.closest('.card');
  b.disabled=true;
  try{
    if(act==='approve'||act==='save'){
      await send('/api/answers/'+ans.dataset.id,{text:ans.querySelector('textarea').value,approve:act==='approve'});
      ans.querySelector('.state').textContent=act==='approve'?'approved ✓':'saved, not approved';
      toast(act==='approve'?'Approved':'Saved');
    } else if(act==='revert'){
      if(!confirm('Go back to the drafted text? Your edits are dropped.')) return;
      await send('/api/answers/'+ans.dataset.id+'/revert'); location.reload();
    } else if(act==='copy'){
      await navigator.clipboard.writeText(ans.querySelector('textarea').value); toast('Copied');
    } else if(act==='applied'){
      const path='/api/jobs/'+card.dataset.id+'/applied';
      await send(path,{applied:true}); card.classList.add('gone');
      offerUndo('Marked applied: '+card.querySelector('h3').textContent, async ()=>{
        await send(path,{applied:false}); card.classList.remove('gone');
      });
    } else if(act==='unapply'){
      await send('/api/jobs/'+card.dataset.id+'/applied',{applied:false});
      card.classList.add('gone'); toast('Back in the queue');
    } else if(act==='skip'){
      const reason=prompt('Skip this job? Optional: why (only for you).','');
      if(reason===null) return;
      const path='/api/jobs/'+card.dataset.id+'/skip';
      await send(path,{skip:true,reason:reason}); card.classList.add('gone');
      offerUndo('Skipped: '+card.querySelector('h3').textContent, async ()=>{
        await send(path,{skip:false}); card.classList.remove('gone');
      });
    } else if(act==='label'){
      const was=card.classList.contains('done');
      await send('/api/labels/'+card.dataset.id,{choice:b.dataset.choice});
      card.querySelectorAll('button.pick').forEach(x=>x.classList.toggle('primary',x===b));
      card.classList.add('done');
      const n=document.getElementById('labelled');
      if(n && !was) n.textContent=String(Number(n.textContent)+1);
      toast('Saved');
    } else if(act==='unskip'){
      await send('/api/jobs/'+card.dataset.id+'/skip',{skip:false});
      card.classList.add('gone'); toast('Back in the queue');
    }
  } catch(err){} finally{ b.disabled=false; }
});
