const TOKEN = document.querySelector('meta[name="review-token"]').content;
function toast(msg){const t=document.getElementById('toast');t.textContent=msg;
t.classList.add('on');clearTimeout(t._h);t._h=setTimeout(()=>t.classList.remove('on'),1800);}
async function send(path, body){
  const r = await fetch(path,{method:'POST',headers:{'Content-Type':'application/json',
    'X-Review-Token':TOKEN},body:JSON.stringify(body||{})});
  if(!r.ok){let m='failed';try{m=(await r.json()).detail||m}catch(e){} toast(m); throw new Error(m);}
}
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
    } else if(act==='applied'||act==='unapply'){
      await send('/api/jobs/'+card.dataset.id+'/applied',{applied:act==='applied'});
      card.classList.add('gone'); toast(act==='applied'?'Marked applied':'Back in the queue');
    } else if(act==='skip'){
      const reason=prompt('Skip this job? Optional: why (only for you).','');
      if(reason===null) return;
      await send('/api/jobs/'+card.dataset.id+'/skip',{skip:true,reason:reason});
      card.classList.add('gone'); toast('Skipped');
    } else if(act==='unskip'){
      await send('/api/jobs/'+card.dataset.id+'/skip',{skip:false});
      card.classList.add('gone'); toast('Back in the queue');
    }
  } catch(err){} finally{ b.disabled=false; }
});
