const links = [["/","Main menu"],["/collection","My Collection"],["/recommend","Deck finder"],["/explorer","Tournaments"]];
const current = document.querySelector("#filters") ? "/explorer" : location.pathname;
const bar = document.createElement("header");
bar.className = "site";
bar.innerHTML = `<div class="frame"><a href="/" class="wordmark">
  <svg width="36" height="36" viewBox="0 0 40 40" fill="none" aria-hidden="true">
    <rect x="3" y="10" width="21" height="27" rx="3" transform="rotate(-12 3 10)" fill="#df633b"/>
    <rect x="14" y="3" width="23" height="31" rx="3" fill="#124f42" stroke="#f8f8f3" stroke-width="2"/>
    <path fill="#fffef6" d="M25 8c1 7 2 9 8 10-6 1-7 3-8 10-1-7-2-9-8-10 6-1 7-3 8-10Z"/>
  </svg>TCG Value Lab</a>
  <nav aria-label="Main menu"></nav>
  <a class="guide" href="/methodology">Methodology</a></div>`;
for (const [href,label] of links) {
  const link = document.createElement("a");
  link.href = href;
  link.textContent = label;
  if (current === href) link.setAttribute("aria-current","page");
  bar.querySelector("nav").append(link);
}
document.body.prepend(bar);
const foot = document.createElement("footer");
foot.className = "frame site-footer";
foot.innerHTML = '<span>TCG Value Lab</span><span><a href="/methodology">Methodology</a><a href="/docs">API docs ↗</a></span>';
document.body.append(foot);
