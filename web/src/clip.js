// The browser button ("bookmarklet") that sends the current page to /clip.
// It runs on the visited page: it reads the page's citation and Open Graph
// metadata, the selection and the readable text, opens /clip on this
// server, and posts them to that window once it says it is ready. The
// address and title also travel in the URL, for pages whose windows can't
// talk to the ones they open.
export function clipBookmarklet(origin) {
  const code = `(()=>{const O=${JSON.stringify(origin)};`
    + `const m=n=>[...document.querySelectorAll('meta[name="'+n+'"],meta[property="'+n+'"]')].map(e=>e.content).filter(Boolean);`
    + `const r=document.querySelector('article,main,[role=main]')||document.body;`
    + `const d={type:'rs-clip',url:location.href,`
    + `title:m('citation_title')[0]||m('og:title')[0]||document.title,`
    + `doi:m('citation_doi')[0]||m('dc.identifier')[0]||m('DC.identifier')[0]||'',`
    + `authors:m('citation_author').length?m('citation_author'):m('author'),`
    + `date:m('citation_publication_date')[0]||m('citation_date')[0]||m('article:published_time')[0]||'',`
    + `site:m('og:site_name')[0]||m('citation_journal_title')[0]||location.hostname,`
    + `description:m('description')[0]||m('og:description')[0]||'',`
    + `selection:String(getSelection()),text:(r.innerText||'').slice(0,1500000)};`
    + `const w=window.open(O+'/clip?url='+encodeURIComponent(d.url)+'&title='+encodeURIComponent(d.title),'rsclip','width=480,height=640');`
    + `const f=e=>{if(e.origin===O&&e.source===w&&e.data==='rs-clip-ready'){w.postMessage(d,O);removeEventListener('message',f)}};`
    + `addEventListener('message',f)})()`
  return `javascript:${encodeURIComponent(code)}`
}
