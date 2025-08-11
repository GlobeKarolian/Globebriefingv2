
const FEED_URL = '../feed.xml';
const NOTES_BASE = '../shownotes/';

const fmtDate = (rfc822) => {
  try { return new Date(rfc822).toLocaleString(undefined,{weekday:'short', year:'numeric', month:'short', day:'numeric'}); }
  catch { return rfc822 }
};

async function loadFeed(){
  const res = await fetch(FEED_URL, {cache:'no-store'});
  const txt = await res.text();
  const xml = new window.DOMParser().parseFromString(txt, 'text/xml');
  const items = Array.from(xml.querySelectorAll('channel > item'));
  const episodes = items.map(it => ({
    title: it.querySelector('title')?.textContent?.trim() || 'Episode',
    pubDate: it.querySelector('pubDate')?.textContent || '',
    enclosure: it.querySelector('enclosure')?.getAttribute('url') || '',
    link: it.querySelector('link')?.textContent || '',
    guid: it.querySelector('guid')?.textContent || ''
  }));
  return episodes;
}

function render(episodes){
  const latest = episodes[0];
  const h2 = document.getElementById('now-title');
  const player = document.getElementById('player');
  const rss = document.getElementById('rss-link');
  const notes = document.getElementById('notes-link');
  const list = document.getElementById('episodes');

  document.getElementById('year').textContent = new Date().getFullYear();
  rss.href = FEED_URL.replace('../','');
  notes.href = NOTES_BASE;

  if(latest){
    h2.textContent = latest.title;
    if(latest.enclosure){
      player.src = latest.enclosure;
      player.setAttribute('aria-label', latest.title);
    }
  } else {
    h2.textContent = 'No episodes found (yet).';
  }

  list.innerHTML = '';
  episodes.forEach((ep, idx) => {
    const li = document.createElement('li');
    const row = document.createElement('div');
    row.className = 'row';

    const t = document.createElement('div');
    t.className = 'title';
    t.textContent = ep.title;

    const d = document.createElement('div');
    d.className = 'date';
    d.textContent = fmtDate(ep.pubDate);

    row.appendChild(t); row.appendChild(d);

    const btn = document.createElement('button');
    btn.className = 'play';
    btn.textContent = idx === 0 ? 'Playing' : 'Play';
    btn.disabled = idx === 0;
    btn.addEventListener('click', () => {
      player.src = ep.enclosure;
      player.play();
      document.querySelectorAll('.play').forEach(b => { b.textContent='Play'; b.disabled=false; });
      btn.textContent = 'Playing'; btn.disabled = true;
      document.getElementById('now-title').textContent = ep.title;
    });

    li.appendChild(row);
    li.appendChild(btn);
    list.appendChild(li);
  });
}

async function init(){
  try{
    const episodes = await loadFeed();
    if(!episodes.length) throw new Error('No episodes in feed');
    render(episodes);
  }catch(e){
    document.getElementById('now-title').textContent = 'No episodes found (yet).';
    console.error(e);
  }
  document.getElementById('btn-refresh').addEventListener('click', init);
}
init();
