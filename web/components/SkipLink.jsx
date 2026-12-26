"use client";
export default function SkipLink() {
  return <a className="hm-skip-link" href="#hm-page-content" onClick={event => {
    const main = document.querySelector('#hm-page-content main') || document.getElementById('hm-page-content');
    if (!main) return;
    event.preventDefault();
    if (!main.hasAttribute('tabindex')) main.setAttribute('tabindex', '-1');
    main.focus(); main.scrollIntoView({block:'start'});
  }}>Bỏ qua điều hướng</a>;
}
