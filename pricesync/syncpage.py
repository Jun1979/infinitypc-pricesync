"""The 'Import price file' page, drawn inside the PriceFlow shell (same sidebar/CSS)."""

SYNC_HTML = """
<div class="head">
  <h1>Import price file</h1>
  <p>Drop a supplier price file, set the margin, review, then push to the website.
     Nothing reaches the store until you press Push.</p>
</div>
<div id="msg"></div>

<div class="panel"><h2>1. Supplier file</h2>
  <div class="toolbar">
    <div class="field" style="min-width:210px"><label for="supplier">Supplier</label><select id="supplier"></select></div>
    <div class="field" style="flex:1;min-width:230px"><label for="file">Price file (PDF or Excel)</label>
      <input type="file" id="file" accept=".pdf,.xlsx,.xlsm"></div>
    <button class="btn" id="readbtn">Read file</button>
    <button class="btn plain" id="mapbtn">Edit supplier mapping</button>
    <button class="btn ghost" id="addsup">+ Add new supplier</button>
  </div>
  <div id="mapbox" style="display:none"></div>
</div>

<div class="panel"><h2>2. Margin<small>VAT-aware margin uses your Settings page: VAT rate, and whether costs and prices include VAT</small></h2>
  <div class="toolbar">
    <div class="field" style="min-width:230px"><label for="mode">Method</label><select id="mode">
      <option value="margin">Margin on net cost (VAT-aware)</option>
      <option value="percent">% added to cost (no VAT handling)</option>
      <option value="fixed">Fixed peso added</option></select></div>
    <div class="field" style="min-width:120px"><label for="amount">Amount</label>
      <input type="number" id="amount" step="0.01"></div>
    <div class="field" style="min-width:230px"><label for="preset">Or use a category margin</label>
      <select id="preset"><option value="">Choose a rate...</option></select></div>
    <div class="field" style="min-width:110px"><label for="rounding">Round up to</label><select id="rounding">
      <option value="0">none</option><option value="1">&#8369;1</option><option value="5">&#8369;5</option><option value="10">&#8369;10</option></select></div>
    <button class="btn ghost" id="markupbtn">Apply to all rows</button>
  </div>
</div>

<div class="panel"><h2>3. Review <small id="count"></small></h2>
  <div class="toolbar"><button class="btn plain" id="allon">Tick all</button>
    <button class="btn plain" id="alloff">Untick all</button></div>
  <div class="scroll" style="max-height:440px;overflow:auto"><table id="grid"></table></div>
  <p style="margin:15px 0 0"><button class="btn ghost" id="checkbtn">Check first (no changes)</button>
    <button class="btn" id="pushbtn">Push to website</button>
    <button class="btn plain" id="setbtn">Website settings</button>
    <button class="btn plain" id="bkbtn">Backup / Restore</button>
    <button class="btn plain" id="histbtn">Past pushes / Undo</button></p>
  <div id="histbox" style="display:none;margin-top:14px;padding:14px;border:1px solid #cbd5d1;border-radius:10px">
    <strong>Past pushes</strong>
    <p class="tiny">Pushed a wrong price? Press <b>Load old prices</b>. The prices from before that push go to the review table above,
      and the website changes only when you press Push. The last 30 pushes are kept on this PC.</p>
    <div class="scroll" style="max-height:260px;overflow:auto"><table id="histgrid"></table></div>
  </div>
  <div id="bkbox" style="display:none;margin-top:14px;padding:14px;border:1px solid #cbd5d1;border-radius:10px">
    <strong>Backup to Google Drive (or any folder)</strong>
    <p class="tiny">Install Google Drive for desktop (Mirror files), then choose a folder inside it. Your suppliers, mappings and website settings
      (including the import key) are copied there every hour. On another PC, choose the same folder and press Restore.
      Use only one PC at a time. Do not share this folder.</p>
    <div class="row">
      <div class="field" style="flex:3"><label for="bk_dir">Backup folder</label><input type="text" id="bk_dir" placeholder="Press Browse..."></div>
      <div class="field" style="flex:0 0 auto;align-self:flex-end"><button class="btn ghost" id="bk_browse">Browse...</button></div>
      <div class="field" style="flex:1"><label for="bk_auto">Auto backup</label><select id="bk_auto"><option value="1">Every hour</option><option value="0">Off</option></select></div>
    </div>
    <button class="btn ghost" id="bk_save">Save folder</button>
    <button class="btn" id="bk_now">Back up now</button>
    <button class="btn plain" id="bk_restore">Restore from this folder</button>
    <select id="bk_hist" style="margin-left:8px"><option value="">Latest backup</option></select>
    <div class="tiny" id="bk_state" style="margin-top:10px"></div>
  </div>
  <div id="setbox" style="display:none;margin-top:14px">
    <div class="row">
      <div class="field" style="flex:2"><label for="push_url">Push URL (https)</label><input type="text" id="push_url"></div>
      <div class="field"><label for="import_key">Import key</label><input type="password" id="import_key" placeholder="(unchanged)"></div>
      <div class="field"><label for="new_avail">New products appear as</label><select id="new_avail">
        <option value="order_basis">Order Basis (shown in the shop at 0 stock)</option>
        <option value="in_stock">In Stock</option>
        <option value="">Auto (hidden until you add stock)</option></select></div>
      <div class="field"><label for="auto_name">Name of new products</label><select id="auto_name">
        <option value="yes">Brand + Model + short description</option>
        <option value="no">Model only</option></select></div>
    </div>
    <button class="btn ghost" id="savebtn">Save</button> <span class="tiny" id="keystate"></span>
  </div>
</div>

<div class="panel" id="admin" style="display:none;border:2px dashed #B91C1C">
  <h2>Super admin<small>Ctrl+Shift+Alt+S to hide</small></h2>
  <button class="btn ghost" id="selftest">Run self-test</button>
  <button class="btn plain" id="audit">Show audit log</button>
  <div class="toolbar" style="margin-top:14px;align-items:flex-end">
    <div class="field" style="min-width:260px"><label for="jump_pct">Ask again when a price moved by (%), 0 = off</label>
      <input type="number" id="jump_pct" min="0" max="1000" step="1"></div>
    <button class="btn ghost" id="jumpsave">Save price-jump limit</button>
  </div>
  <pre id="adminout" style="max-height:260px;overflow:auto;font-size:12.5px"></pre>
</div>
"""

SYNC_JS = """
<script>
const $=id=>document.getElementById(id);
let S=null;
function say(t,ok){const m=$('msg');m.innerHTML=t?`<div class="msg ${ok?'ok':'err'}">${esc(t)}</div>`:'';}
function esc(s){return String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function show(id,on){$(id).style.display=on?'':'none';}
function flip(id){show(id,getComputedStyle($(id)).display==='none');}
async function api(url,body,form){
  const o={method:body||form?'POST':'GET'};
  if(form)o.body=form;else if(body){o.headers={'Content-Type':'application/json'};o.body=JSON.stringify(body);}
  const r=await fetch(url,o);let j={};try{j=await r.json();}catch(e){}j._status=r.status;return j;}

let SORT={k:'category',d:1};
function sortedRows(){
  const num=['cost','srp','price'].includes(SORT.k),cmp=(a,b)=>String(a??'').localeCompare(String(b??''),undefined,{numeric:true,sensitivity:'base'});
  return S.rows.slice().sort((a,b)=>{
    let c=num?((a[SORT.k]??-1)-(b[SORT.k]??-1)):cmp(a[SORT.k],b[SORT.k]);
    if(!c&&SORT.k!=='category')c=cmp(a.category,b.category);
    if(!c)c=cmp(a.model,b.model);
    return c*SORT.d;});
}
async function load(){
  S=await api('/api/sync/state');
  const keep=window._sel||$('supplier').value;window._sel=null;
  $('supplier').innerHTML=Object.keys(S.mappings).map(n=>`<option>${esc(n)}</option>`).join('');
  if(S.mappings[keep])$('supplier').value=keep;
  $('preset').innerHTML='<option value="">Choose a rate...</option>'+S.presets.map(
    p=>`<option value="${p[1]}">${esc(p[0])} - ${p[1]}%</option>`).join('');
  $('mode').value=S.settings.markup_mode;$('amount').value=S.settings.markup_amount;
  $('rounding').value=S.settings.rounding;$('push_url').value=S.settings.push_url;$('new_avail').value=S.settings.new_availability??'order_basis';$('auto_name').value=S.settings.auto_name===false?'no':'yes';
  if(document.activeElement!==$('jump_pct'))$('jump_pct').value=S.settings.price_jump_pct;
  $('keystate').textContent=S.settings.import_key_set?'Key saved.':'Key NOT set yet.';
  const lab={above_srp:'above SRP',zero_price:'zero'};
  const flagText=r=>r.flags.map(f=>f==='big_jump'?`changed ${r.jump_pct>0?'+':''}${r.jump_pct}% (was ${r.last_price})`:f==='below_cost'?`below cost (break-even ${r.break_even.toFixed(2)})`:lab[f]).join(', ');
  $('count').textContent=S.rows.length?`(${S.rows.filter(r=>r.include).length} of ${S.rows.length} ticked)`:'';
  const cols=[['model','Model'],['description','Description'],['category','Category'],['cost','Cost','n'],['srp','SRP','n'],['price','Price','n']];
  const arrow=k=>SORT.k===k?(SORT.d>0?' ▲':' ▼'):'';
  const rowsView=sortedRows();
  $('grid').innerHTML='<tr><th></th>'+cols.map(c=>`<th class="${c[2]||''}" data-sort="${c[0]}" style="cursor:pointer" title="Click to sort">${c[1]}${arrow(c[0])}</th>`).join('')+'<th>Auto-fill</th><th>Flags</th></tr>'+
  (S.rows.length?rowsView.map(r=>`<tr style="${r.include?'':'opacity:.45'}"><td><input type="checkbox" ${r.include?'checked':''} data-inc="${r.id}"></td>
    <td>${r.image?`<img src="/api/sync/img/${esc(r.image)}" style="width:44px;height:44px;object-fit:contain;display:block;margin-bottom:3px">`:''}${esc(r.model)}${r.store_name?`<div class="tiny" style="color:#0F766E">${esc(r.store_name)}</div>`:''}</td><td>${esc(r.description)}</td><td>${esc(r.category)}</td>
    <td class="n">${r.cost.toFixed(2)}</td><td class="n">${r.srp==null?'':r.srp.toFixed(2)}</td>
    <td class="n"><input type="number" step="0.01" style="width:96px" value="${r.price}" data-price="${r.id}"></td>
    <td class="tiny">${r.image?'🖼 ':''}${r.spec_count?r.spec_count+' specs · ':''}${r.tag_list.length} tags</td>
    <td class="neg">${flagText(r)}</td></tr>`).join('')
   :'<tr><td colspan="9" class="tiny" style="padding:18px 8px">Nothing loaded yet. Choose a file and press Read file.</td></tr>');
  $('grid').querySelectorAll('[data-sort]').forEach(th=>th.onclick=()=>{
    const k=th.dataset.sort;SORT=SORT.k===k?{k,d:-SORT.d}:{k,d:1};load();});
  $('grid').querySelectorAll('[data-inc]').forEach(el=>el.onchange=async e=>{await api('/api/sync/row',{id:+el.dataset.inc,include:el.checked});load();});
  $('grid').querySelectorAll('[data-price]').forEach(el=>el.onchange=async e=>{await api('/api/sync/row',{id:+el.dataset.price,price:el.value});load();});
  buildMap();
}
function buildMap(isNew){
  const n=isNew?'':$('supplier').value,
    m=isNew?{aliases:{model:['model','item','part no','sku'],description:['description','item description'],
      cost:['dealer price','dealer','dp'],srp:['srp','retail'],category:[]}}:(S.mappings[n]||{aliases:{}});
  const f=['model','description','cost','srp','category'];
  $('mapbox').innerHTML=`<div class="row"><div class="field"><label>Supplier name</label><input type="text" id="mp_name" value="${esc(n)}"></div>
    <div class="field"><label>Default category</label><input type="text" id="mp_cat" value="${esc(m.default_category||'')}"></div>
    <div class="field"><label>Category comes from</label><select id="mp_catsrc">
      <option value="no"${m.category_from_sheet?'':' selected'}>Category column / default category</option>
      <option value="yes"${m.category_from_sheet?' selected':''}>Excel tab (sheet) names</option></select></div>
    <div class="field"><label>Is the cost in the file ALREADY including the 12% VAT?</label><select id="mp_vat">
      <option value="">Follow Settings</option><option value="yes"${m.cost_includes_vat===true?' selected':''}>Yes, already includes VAT (nothing more to add)</option>
      <option value="no"${m.cost_includes_vat===false?' selected':''}>No, VAT is added on top at invoice (e.g. Dealer Price)</option></select></div></div>`+
    f.map(k=>`<div class="field"><label>${k} (header names in the file, comma separated)</label><input type="text" id="mp_${k}" value="${esc((m.aliases[k]||[]).join(', '))}"></div>`).join('')+
    '<button class="btn ghost" id="mapsave">Save mapping</button> <span class="tiny">'+(isNew?'Type the new supplier name, check the header names, then save.':'Change the name and save to copy this as a new supplier.')+' Vizmin columns are always ignored.</span>';
  if(isNew){$('mapbox').style.display='block';$('mp_name').focus();}
  $('mapsave').onclick=async()=>{const al={};f.forEach(k=>al[k]=$('mp_'+k).value);
    const j=await api('/api/sync/mapping',{name:$('mp_name').value,default_category:$('mp_cat').value,cost_includes_vat:$('mp_vat').value,category_from_sheet:$('mp_catsrc').value,aliases:al});
    j.ok?(say('Mapping saved.',1),window._sel=$('mp_name').value.trim().slice(0,60),load()):say(j.error,0);};
}
$('supplier').onchange=()=>S&&buildMap();
$('mapbtn').onclick=()=>flip('mapbox');
$('addsup').onclick=()=>buildMap(true);
$('setbtn').onclick=()=>flip('setbox');
$('preset').onchange=()=>{if($('preset').value){$('mode').value='margin';$('amount').value=$('preset').value;}};
$('readbtn').onclick=async()=>{const f=$('file').files[0];if(!f)return say('Choose a file first.',0);
  const fd=new FormData();fd.append('file',f);fd.append('supplier',$('supplier').value);
  $('readbtn').disabled=true;const j=await api('/api/sync/parse',null,fd);$('readbtn').disabled=false;
  j.ok?(say(`${j.count} items read. Review below, then push.`,1),load()):say(j.error,0);};
$('markupbtn').onclick=async()=>{const j=await api('/api/sync/markup',{mode:$('mode').value,amount:$('amount').value,rounding:$('rounding').value});
  j.ok?(say('Margin applied.',1),load()):say(j.error,0);};
$('allon').onclick=async()=>{await api('/api/sync/include',{all:true});load();};
$('alloff').onclick=async()=>{await api('/api/sync/include',{all:false});load();};
$('savebtn').onclick=async()=>{const j=await api('/api/sync/settings',{push_url:$('push_url').value,import_key:$('import_key').value,new_availability:$('new_avail').value,auto_name:$('auto_name').value});
  $('import_key').value='';j.ok?(say('Website settings saved.',1),load()):say(j.error,0);};
function catList(j){let t='';const cs=j.category_summary||{};const k=Object.keys(cs);
  if(k.length)t+=' Goes to: '+k.slice(0,10).map(x=>x+' ('+cs[x]+')').join('; ')+(k.length>10?' ...':'')+'.';
  if(j.relocated)t+=' Moved from sheet-name categories: '+j.relocated+'.';
  if(j.new_categories&&j.new_categories.length)t+=' New main categories: '+j.new_categories.join(', ')+'.';
  if(j.new_subcategories&&j.new_subcategories.length)t+=' New subcategories: '+j.new_subcategories.join(', ')+'.';
  return t;}
function newList(j){return j.new_models&&j.new_models.length?' New names: '+j.new_models.slice(0,12).join('; ')+(j.new_models.length>12?' ... and '+(j.new_models.length-12)+' more.':''):'';}
$('checkbtn').onclick=async()=>{
  $('checkbtn').disabled=true;const j=await api('/api/sync/check',{});$('checkbtn').disabled=false;
  j.ok?say(`CHECK ONLY, nothing was changed. Would update ${j.updated} price(s), ${j.unchanged} already the same, `+
          `${j.inserted} would be ADDED as new products (stock 0), ${j.skipped} skipped. Pictures that would be uploaded: ${j.images_possible}. Descriptions to fill: ${j.described}.`+newList(j)+catList(j),1):say(j.error,0);};
async function doPush(force){
  const n=S.rows.filter(r=>r.include).length;
  if(!force&&!confirm(`Push ${n} item(s) to the LIVE website? Price and cost of matching products will be overwritten; new models are added with stock 0 and filled in with description, specs, tags, picture and availability.`))return;
  $('pushbtn').disabled=true;const j=await api('/api/sync/push',{force});$('pushbtn').disabled=false;
  if(j.needs_confirm){if(confirm(j.error+'\\nPush anyway?'))return doPush(true);return;}
  j.ok?say(`Done. Updated ${j.updated}, unchanged ${j.unchanged}, new ${j.inserted}, skipped ${j.skipped}. Descriptions filled: ${j.described}. Pictures uploaded: ${j.images_saved}.`+newList(j)+catList(j)+
          (j.backups&&j.backups.length?' Backup: '+j.backups[0]+'.':'')+(j.errors.length?' Notes: '+j.errors.slice(0,3).join(' | '):''),1):say(j.error,0);
  if($('histbox').style.display!=='none')histLoad();}
async function histLoad(){
  const j=await api('/api/sync/history');if(!j.ok)return;
  $('histgrid').innerHTML='<tr><th>Date</th><th>Supplier</th><th class="n">Items sent</th><th class="n">Prices changed</th><th></th></tr>'+
    (j.pushes.length?j.pushes.map(p=>`<tr><td>${esc(p.ts)}</td><td>${esc(p.supplier)}</td><td class="n">${p.items}</td><td class="n">${p.can_undo}</td>
      <td>${p.can_undo?`<button class="btn ghost" data-undo="${p.id}">Load old prices</button>`:'<span class="tiny">nothing to undo</span>'}</td></tr>`).join('')
    :'<tr><td colspan="5" class="tiny" style="padding:14px 8px">No pushes recorded yet.</td></tr>');
  $('histgrid').querySelectorAll('[data-undo]').forEach(b=>b.onclick=async()=>{
    if(S.rows.length&&!confirm('Replace the rows in the review table with the old prices? The website is not changed yet.'))return;
    const r=await api('/api/sync/history/load',{id:+b.dataset.undo});
    r.ok?(say(`${r.count} old price(s) loaded for review. Press Push to website to put them back.`,1),load()):say(r.error,0);});
}
$('histbtn').onclick=()=>{flip('histbox');if($('histbox').style.display!=='none')histLoad();};
$('jumpsave').onclick=async()=>{const j=await api('/api/sync/settings',{price_jump_pct:$('jump_pct').value});
  j.ok?(say('Price-jump limit saved.',1),load()):say(j.error,0);};
$('pushbtn').onclick=()=>doPush(false);
document.addEventListener('keydown',e=>{if(e.ctrlKey&&e.shiftKey&&e.altKey&&e.code==='KeyS'){e.preventDefault();flip('admin');}});
$('selftest').onclick=async()=>{const j=await api('/api/sync/admin/selftest',{});$('adminout').textContent=(j.ok?'ALL PASS\\n':'FAILED\\n')+JSON.stringify(j.checks,null,1);};
$('audit').onclick=async()=>{const j=await api('/api/sync/admin/audit');$('adminout').textContent=j.rows.map(r=>`${r.ts}  ${r.action}  ${r.detail}`).join('\\n');};
async function bkLoad(){
  const j=await api('/api/sync/backup/state');if(!j.ok)return;
  if(document.activeElement!==$('bk_dir'))$('bk_dir').value=j.dir||'';
  $('bk_auto').value=(j.dir&&!j.auto)?'0':'1';
  $('bk_hist').innerHTML='<option value="">Latest backup</option>'+j.history.map(h=>`<option value="${esc(h.file)}">${esc(h.time)} - ${esc(h.machine)}</option>`).join('');
  let t=j.last_ok?'Last backup from this PC: '+j.last_ok+'. ':'No backup made from this PC yet. ';
  if(j.latest)t+='In the folder: '+j.latest.time+' from '+j.latest.machine+' ('+j.latest.suppliers+' suppliers). ';
  if(j.conflict)t+='NOTE: this is not the backup this PC made - press Restore to load it, or Back up now to replace it. ';
  if(j.last_error)t+='Problem: '+j.last_error;
  $('bk_state').textContent=t;
}
$('bkbtn').onclick=()=>{const b=$('bkbox');b.style.display=b.style.display==='none'?'block':'none';if(b.style.display==='block')bkLoad();};
$('bk_browse').onclick=async()=>{const j=await api('/api/sync/backup/browse',{});if(j.dir)$('bk_dir').value=j.dir;else say('No folder chosen. You can also paste the folder path.',0);};
$('bk_save').onclick=async()=>{const j=await api('/api/sync/backup/config',{dir:$('bk_dir').value,auto:$('bk_auto').value==='1'});
  j.ok?(say('Backup folder saved.',1),bkLoad()):say(j.error,0);};
$('bk_now').onclick=async()=>{
  await api('/api/sync/backup/config',{dir:$('bk_dir').value,auto:$('bk_auto').value==='1'});
  let j=await api('/api/sync/backup/now',{});
  if(!j.ok&&j.conflict&&confirm(j.error+'\\n\\nOverwrite the backup in the folder with the data of this PC?'))j=await api('/api/sync/backup/now',{force:true});
  j.ok?say('Backup saved '+j.time+'.',1):say(j.error,0);bkLoad();};
$('bk_restore').onclick=async()=>{
  if(!confirm('Replace the suppliers, mappings and website settings on THIS PC with the backup? (A copy of the current ones is kept in the data folder.)'))return;
  const j=await api('/api/sync/backup/restore',{file:$('bk_hist').value});
  j.ok?(say('Restored from '+j.from+' ('+j.time+').',1),load(),bkLoad()):say(j.error,0);};

load();
</script>
"""
