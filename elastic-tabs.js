// FMV-NAV-LEDGER-TAB-001 travel curve, adapted to two web tabs.
function elasticTabs(rail) {
    const slots = [...rail.querySelectorAll('[data-tab]')];
    const thumb = rail.querySelector('[data-thumb]');
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    let frame = 0;
    let selected;
    let center = 0;
    let width = 0;

    function draw(x, w, height = 1) {
        center = x;
        width = w;
        thumb.style.width = `${w}px`;
        thumb.style.transform = `translateX(${x - w / 2}px) scaleY(${height})`;
    }

    function select(key, animate = true) {
        const slot = slots.find(item => item.dataset.tab === key);
        if (!slot) return;
        const previous = selected;
        selected = key;
        for (const item of slots) item.setAttribute('aria-selected', item === slot ? 'true' : 'false');
        cancelAnimationFrame(frame);
        const targetWidth = slot.offsetWidth;
        const target = slot.offsetLeft + targetWidth / 2;
        if (!animate || !previous || !width || reduced.matches) return draw(target, targetWidth);
        const start = performance.now();
        const from = center;
        const initialWidth = width;
        const travel = target - from;
        const stretch = Math.min(28, Math.abs(travel) * .24);
        function move(now) {
            const p = Math.min(1, (now - start) / 420);
            const ease = 1 - (1 - p) ** 3;
            const wave = Math.sin(Math.PI * p);
            draw(from + travel * ease + Math.sin(2 * Math.PI * p) * (1 - p) * travel * .045,
                initialWidth + (targetWidth - initialWidth) * ease + wave * stretch, 1 - .045 * wave);
            if (p < 1) frame = requestAnimationFrame(move);
        }
        frame = requestAnimationFrame(move);
    }

    new ResizeObserver(() => { if (selected) select(selected, false); }).observe(rail);
    reduced.addEventListener('change', () => { if (selected) select(selected, false); });
    return select;
}
