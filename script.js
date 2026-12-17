/* ============ Section tabs ============ */
(function initTabs() {
    const sections = document.querySelectorAll('main > .section');
    if (!sections.length) return;
    document.body.classList.add('tabbed');

    function show(id) {
        let target = null;
        sections.forEach(s => { if (s.id === id) target = s; });
        if (!target) { target = sections[0]; id = target.id; }
        sections.forEach(s => s.classList.toggle('active', s === target));
        document.querySelectorAll('.nav-links a[href^="#"]').forEach(a => {
            a.classList.toggle('active-tab', a.getAttribute('href') === '#' + id);
        });
        // keep the language toggle pointing at the same tab
        document.querySelectorAll('.lang-toggle .lang').forEach(a => {
            a.href = a.href.split('#')[0] + '#' + id;
        });
        window.scrollTo(0, 0);
    }

    window.addEventListener('hashchange', () => show(location.hash.slice(1)));
    show(location.hash.slice(1));
})();

/* ============ Music tab: drawn from music.json, which a daily job refreshes ============ */
(function initMusic() {
    const section = document.getElementById('music');
    if (!section) return;

    const zh = document.body.classList.contains('zh');
    const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    const T = zh ? {
        streams: n => `${n} 播放`,
        board: b => /飙升榜/.test(b) ? '网易云音乐飙升榜' : b,
        likes: n => `${n} 红心`,
        day: d => `${d.getUTCMonth() + 1}月${d.getUTCDate()}日`,
        released: d => `${d.getUTCFullYear()}年${d.getUTCMonth() + 1}月`,
        empty: '每天的数据会从明天开始显示。',
    } : {
        streams: n => `${n} streams`,
        board: b => /飙升榜/.test(b) ? 'NetEase Rising Chart (飙升榜)' : b,
        likes: n => `${n} likes`,
        day: d => `${MONTHS[d.getUTCMonth()]} ${d.getUTCDate()}`,
        released: d => `${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}`,
        empty: 'Daily numbers start showing up tomorrow.',
    };
    const fmt = n => Number(n).toLocaleString('en-US');
    const toDate = s => new Date(s + 'T00:00:00Z');
    const pick = name => section.querySelector(`[data-music="${name}"]`);
    let data = null;

    function songRow(item, href, meta) {
        const a = document.createElement('a');
        a.className = 'song-row';
        a.href = href;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        if (item.cover) {
            const img = document.createElement('img');
            img.src = item.cover;
            img.alt = '';
            img.loading = 'lazy';
            img.referrerPolicy = 'no-referrer';
            a.append(img);
        }
        const text = document.createElement('span');
        text.className = 'song-text';
        const name = document.createElement('span');
        name.className = 'song-name';
        name.textContent = item.name;
        const sub = document.createElement('span');
        sub.className = 'song-meta';
        sub.textContent = meta;
        text.append(name, sub);
        a.append(text);
        return a;
    }

    function fillNumbers() {
        if (data.streams != null) pick('streams').textContent = fmt(data.streams);
        if (data.likes != null) {
            pick('likes').textContent = fmt(data.likes);
            pick('likes-stat').hidden = false;
        }
        const top = pick('top');
        top.textContent = '';
        (data.top || []).forEach(s => {
            const li = document.createElement('li');
            const meta = (s.streams != null ? T.streams(fmt(s.streams)) + ' · ' : '') + T.likes(fmt(s.likes));
            li.append(songRow(s, `https://music.163.com/song?id=${s.id}`, meta));
            top.append(li);
        });
        const charted = pick('charted');
        charted.textContent = '';
        (data.charted || []).forEach(s => {
            const li = document.createElement('li');
            li.append(songRow(s, `https://music.163.com/song?id=${s.id}`, T.board(s.board)));
            charted.append(li);
        });
        pick('charted-block').hidden = !(data.charted || []).length;
        const latest = pick('latest');
        latest.textContent = '';
        if (data.latest) {
            const l = data.latest;
            latest.append(songRow(l, `https://music.163.com/album?id=${l.id}`, T.released(toDate(l.date))));
        }
    }

    /* ---- daily bar charts: one series each, so no legend; the heading names it ---- */
    const NS = 'http://www.w3.org/2000/svg';
    const svgEl = (tag, attrs) => {
        const e = document.createElementNS(NS, tag);
        for (const k in attrs) e.setAttribute(k, attrs[k]);
        return e;
    };
    const niceMax = v => {
        if (v <= 0) return 1;
        const p = Math.pow(10, Math.floor(Math.log10(v)));
        for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= v) return m * p;
        return 10 * p;
    };
    const trim = x => x.toFixed(1).replace(/\.0$/, '');
    const compact = v => v === 0 ? '0' : v >= 1e6 ? trim(v / 1e6) + 'M' : trim(v / 1e3) + 'K';

    // Up to 30 calendar days ending at the newest entry; a missed day stays as a gap.
    function lastDays(daily) {
        if (!daily.length) return [];
        const byDate = new Map(daily.map(d => [d.date, d]));
        const end = toDate(daily[daily.length - 1].date);
        const days = [];
        for (let i = 29; i >= 0; i--) {
            const date = new Date(end - i * 864e5).toISOString().slice(0, 10);
            if (date >= daily[0].date) days.push(byDate.get(date) || { date });
        }
        return days;
    }

    function drawChart(box) {
        const key = box.dataset.key;
        const area = box.querySelector('.chart-area');
        const days = lastDays(data.daily || []);
        const values = days.map(d => d[key]);
        const known = values.filter(v => v != null);

        const heading = box.querySelector('.group-heading');
        let latestTag = heading.querySelector('.chart-latest');
        const lastIdx = values.map(v => v != null).lastIndexOf(true);
        if (lastIdx >= 0) {
            if (!latestTag) {
                latestTag = document.createElement('span');
                latestTag.className = 'chart-latest';
                heading.append(latestTag);
            }
            latestTag.textContent = `${fmt(values[lastIdx])} · ${T.day(toDate(days[lastIdx].date))}`;
        }

        area.textContent = '';
        if (!known.length) {
            const p = document.createElement('p');
            p.className = 'chart-empty';
            p.textContent = T.empty;
            area.append(p);
            return;
        }
        const W = area.clientWidth;
        if (!W) return; // tab hidden; drawn again when it opens

        const H = 150, padL = 40, padT = 8, padB = 22, SLOTS = 30;
        const plotW = W - padL, plotH = H - padT - padB, base = padT + plotH;
        const max = niceMax(Math.max(...known, 0));
        const y = v => base - (Math.max(v, 0) / max) * plotH;
        const svg = svgEl('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}` });
        svg.setAttribute('aria-label', heading.firstChild.textContent.trim());

        const tickText = t => (max >= 10000 ? compact(t) : fmt(t));
        [0, max / 2, max].forEach(t => {
            const yy = Math.round(y(t)) + 0.5;
            svg.append(svgEl('line', { x1: padL, x2: W, y1: yy, y2: yy, class: 'chart-grid' }));
            const label = svgEl('text', { x: padL - 8, y: yy + 3.5, 'text-anchor': 'end', class: 'chart-tick' });
            label.textContent = tickText(t);
            svg.append(label);
        });

        const tip = document.createElement('div');
        tip.className = 'chart-tip';
        const tipValue = document.createElement('strong');
        const tipDate = document.createElement('span');
        tip.append(tipValue, tipDate);

        const slot = plotW / SLOTS;
        const bw = Math.min(24, Math.max(slot - 2, 1));
        days.forEach((d, i) => {
            const v = d[key];
            const x = padL + i * slot + (slot - bw) / 2;
            const g = svgEl('g', { class: 'chart-bar', tabindex: '0' });
            g.setAttribute('aria-label', `${T.day(toDate(d.date))}: ${v == null ? '—' : fmt(v)}`);
            if (v != null && v > 0) {
                const top = y(v), h = base - top, r = Math.min(4, bw / 2, h);
                g.append(svgEl('path', {
                    d: `M${x},${base}V${top + r}Q${x},${top} ${x + r},${top}H${x + bw - r}Q${x + bw},${top} ${x + bw},${top + r}V${base}Z`,
                }));
            }
            g.append(svgEl('rect', { x: padL + i * slot, y: padT, width: slot, height: plotH, class: 'chart-hit' }));
            const show = () => {
                tipValue.textContent = v == null ? '—' : fmt(v);
                tipDate.textContent = T.day(toDate(d.date));
                tip.style.display = 'block';
                const half = tip.offsetWidth / 2;
                const cx = Math.min(Math.max(x + bw / 2, half), W - half);
                tip.style.left = `${cx}px`;
                tip.style.top = `${v != null && v > 0 ? y(v) : base}px`;
            };
            const hide = () => { tip.style.display = 'none'; };
            g.addEventListener('pointerenter', show);
            g.addEventListener('focus', show);
            g.addEventListener('pointerleave', hide);
            g.addEventListener('blur', hide);
            svg.append(g);
        });

        const dateLabel = (i, anchor, x) => {
            const t = svgEl('text', { x, y: H - 5, 'text-anchor': anchor, class: 'chart-date' });
            t.textContent = T.day(toDate(days[i].date));
            svg.append(t);
        };
        dateLabel(0, 'start', padL);
        if (days.length > 1) dateLabel(days.length - 1, 'end', padL + days.length * slot);

        area.append(svg, tip);
    }

    const drawCharts = () => {
        if (data) section.querySelectorAll('.daily-chart').forEach(drawChart);
    };

    fetch('/music.json', { cache: 'no-cache' })
        .then(r => (r.ok ? r.json() : Promise.reject(r.status)))
        .then(json => {
            data = json;
            fillNumbers();
            drawCharts();
        })
        .catch(() => {});

    window.addEventListener('hashchange', () => { if (location.hash === '#music') drawCharts(); });
    let resizeTimer;
    window.addEventListener('resize', () => {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(drawCharts, 150);
    });
})();
