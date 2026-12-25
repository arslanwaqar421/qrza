/** Scrolls a sideways menu, and nothing else, so its open link is in the middle. */
export function showCurrent(nav: HTMLElement | null): void {
  const link = nav?.querySelector<HTMLElement>("[aria-current]");
  if (!nav || !link || nav.scrollWidth <= nav.clientWidth) return;
  nav.scrollLeft = link.offsetLeft - (nav.clientWidth - link.offsetWidth) / 2;
}
