const GLASS_DATA = {
    dark: {
        shade: '/svetlo-tien-tmavy.webp',
        back: '/svetlo-pozadie-tmavy.webp',
        map: '/svetlo-mapy-tmavy.webp',
        sphere: [
            1108.2,
            346.2,
            117.8
        ],
        glint: [
            1168,
            262
        ],
        image: '.rd-optic-dark',
        ext: '.rd-optic-ext-dark'
    },
    light: {
        shade: '/svetlo-tien-svetly.webp',
        back: '/svetlo-pozadie-svetly.webp',
        map: '/svetlo-mapy-svetly.webp',
        sphere: [
            1099.8,
            342.6,
            115.3
        ],
        glint: [
            1168,
            263
        ],
        image: '.rd-optic-day',
        ext: '.rd-optic-ext-day'
    }
};
const EXT_LEFT = 1344;
let glassOff = false;
class RedimoOptics extends HTMLElement {
    events;
    glass;
    glassCanvas;
    glassPending = false;
    glassWant = '';
    glassTimer = 0;
    glassWatch = 0;
    glassTheme = '';
    photoStart = 0;
    extTheme = '';
    extPending = false;
    glassMaps = {};
    alignLight = ()=>{};
    view;
    themes;
    imageSize;
    visible = false;
    enabled = true;
    reduced = false;
    x = 0;
    y = 0;
    targetX = 0;
    targetY = 0;
    frame = 0;
    last = 0;
    touchTimer = 0;
    materialRequest = 0;
    connectedCallback() {
        if (this.events) return;
        const signal = (this.events = new AbortController()).signal;
        const reduce = matchMedia('(prefers-reduced-motion: reduce)');
        const forced = matchMedia('(forced-colors: active)');
        const system = matchMedia('(prefers-color-scheme: dark)');
        this.reduced = reduce.matches;
        try {
            this.enabled = sessionStorage.getItem('rd-home-motion') !== 'off';
        } catch  {}
        const image = this.querySelector('.rd-optic-dark');
        const registration = this.querySelector('[data-light-registration]');
        const alignLight = ()=>{
            const w = image.offsetWidth, h = image.offsetHeight, style = getComputedStyle(image);
            if (!w || !h) return;
            const scale = (style.objectFit === 'contain' ? Math.min : Math.max)(w / 1672, h / 941);
            const positions = style.objectPosition.split(' ').map((value)=>value.endsWith('%') ? parseFloat(value) / 100 : .5);
            const left = (w - 1672 * scale) * positions[0], top = (h - 941 * scale) * (positions[1] ?? .5);
            registration.setAttribute('transform', 'translate(' + left + ' ' + top + ') scale(' + scale + ')');
            const canvas = this.glassCanvas;
            if (!canvas) return;
            const iw = 1672 * scale, ih = 941 * scale, dpr = window.devicePixelRatio || 1;
            const plate = image.parentElement, turned = getComputedStyle(plate).transform !== 'none';
            let x0 = left, y0 = top, x1 = left + iw, y1 = top + ih;
            const wide = style.objectFit === 'contain' && left > 1;
            const extended = wide && !!this.glassTheme && this.extTheme === this.glassTheme;
            if (wide && !extended) this.wantExt();
            if (extended) x0 = Math.max(0, left - EXT_LEFT * scale);
            if (!turned) {
                const box = plate.getBoundingClientRect(), snap = (v)=>Math.round(v * dpr) / dpr;
                x0 = snap(box.left + x0) - box.left;
                x1 = snap(box.left + left + iw) - box.left;
                y0 = snap(box.top + top) - box.top;
                y1 = snap(box.top + top + ih) - box.top;
            }
            canvas.style.left = x0 + 'px';
            canvas.style.top = y0 + 'px';
            canvas.style.width = x1 - x0 + 'px';
            canvas.style.height = y1 - y0 + 'px';
            this.glass?.setBox((x1 - x0) / iw, (y1 - y0) / ih, (x0 - left) / iw, 1 - (y1 - top) / ih, extended);
            this.photoStart = (left - x0) / (x1 - x0);
            this.glass?.setTiltFrame((.66 * w - left) / iw, 1 - (.48 * h - top) / ih, iw / 1400, ih / 1400);
        };
        this.alignLight = alignLight;
        this.glassCanvas = this.querySelector('.rd-svetlo') ?? undefined;
        this.imageSize = new ResizeObserver(alignLight);
        this.imageSize.observe(image);
        alignLight();
        window.addEventListener('resize', alignLight, {
            passive: true,
            signal
        });
        const chooseMaterial = ()=>{
            const attribute = document.documentElement.dataset.theme;
            const material = forced.matches || attribute === 'hc' ? 'hc' : attribute === 'dark' || !attribute && system.matches ? 'dark' : 'light';
            const request = ++this.materialRequest;
            const image = this.querySelector(material === 'hc' ? '.rd-optic-hc img' : material === 'light' ? '.rd-optic-day' : '.rd-optic-dark');
            const show = ()=>{
                if (signal.aborted || request !== this.materialRequest) return;
                this.style.setProperty('--rd-show-day', material === 'light' ? '1' : '0');
                this.style.setProperty('--rd-show-hc', material === 'hc' ? '1' : '0');
                this.dataset.material = material;
                this.dataset.render = material === 'hc' ? 'vector' : 'photo';
                if (this.glassPending && material !== 'hc') {
                    this.glassPending = false;
                    void this.loadGlass(forced);
                }
                this.syncGlass();
            };
            image.decode().then(show).catch(()=>{
                if (image.complete && image.naturalWidth) show();
            });
        };
        this.themes = new MutationObserver(chooseMaterial);
        this.themes.observe(document.documentElement, {
            attributes: true,
            attributeFilter: [
                'data-theme'
            ]
        });
        forced.addEventListener('change', chooseMaterial, {
            signal
        });
        system.addEventListener('change', chooseMaterial, {
            signal
        });
        chooseMaterial();
        reduce.addEventListener('change', ()=>{
            this.reduced = reduce.matches;
            this.neutral(true);
            this.syncGlass();
        }, {
            signal
        });
        window.addEventListener('redimo:motion', (event)=>{
            if (typeof event.detail?.enabled !== 'boolean') return;
            this.enabled = event.detail.enabled;
            this.neutral(true);
            this.syncGlass();
        }, {
            signal
        });
        window.addEventListener('redimo:phase', (event)=>{
            const i = event.detail?.index;
            if (i === 0 || i === 1 || i === 2) this.dataset.phase = String(i);
        }, {
            signal
        });
        const point = (event)=>{
            if (!this.mayMove()) return;
            if (event.pointerType === 'touch' && event.type === 'pointermove' && !event.buttons) return;
            const r = this.getBoundingClientRect();
            clearTimeout(this.touchTimer);
            this.aim(2 * (event.clientX - r.left) / r.width - 1, 2 * (event.clientY - r.top) / r.height - 1);
            const c = this.glassCanvas?.getBoundingClientRect();
            if (this.glass && c && c.width) this.glass.setPointer(2 * ((event.clientX - c.left) / c.width - this.photoStart) / (1 - this.photoStart) - 1, 1 - 2 * (event.clientY - c.top) / c.height);
        };
        window.addEventListener('pointermove', point, {
            passive: true,
            signal
        });
        window.addEventListener('pointerdown', point, {
            passive: true,
            signal
        });
        window.addEventListener('pointerup', (event)=>{
            if (event.pointerType === 'touch') this.touchTimer = window.setTimeout(()=>this.neutral(), 520);
        }, {
            passive: true,
            signal
        });
        window.addEventListener('pointercancel', ()=>this.neutral(), {
            passive: true,
            signal
        });
        document.documentElement.addEventListener('pointerleave', (event)=>{
            if (event.pointerType !== 'touch') this.neutral();
        }, {
            signal
        });
        window.addEventListener('redimo:tilt', (event)=>{
            const { x, y } = event.detail || {};
            if (!this.mayMove() || !Number.isFinite(x) || !Number.isFinite(y)) return;
            clearTimeout(this.touchTimer);
            this.aim(x, y);
            if (x || y) this.glass?.setPointer(x * 1.1, -y);
            else this.glass?.releasePointer();
        }, {
            signal
        });
        window.addEventListener('blur', ()=>this.neutral(true), {
            signal
        });
        window.addEventListener('pagehide', ()=>this.neutral(true), {
            signal
        });
        document.addEventListener('visibilitychange', ()=>{
            this.neutral(true);
            this.syncGlass();
        }, {
            signal
        });
        this.view = new IntersectionObserver(([entry])=>{
            this.visible = entry.isIntersecting;
            this.toggleAttribute("data-in-view", this.visible);
            if (!this.visible) this.neutral(true);
            this.syncGlass();
        });
        this.view.observe(this);
        const later = window.requestIdleCallback;
        if (later) later(()=>this.loadGlass(forced), {
            timeout: 1800
        });
        else this.glassTimer = window.setTimeout(()=>this.loadGlass(forced), 700);
    }
    glassMap(theme) {
        const load = (src)=>new Promise((ok, fail)=>{
                const image = new Image();
                image.decoding = 'async';
                image.onload = ()=>ok(image);
                image.onerror = ()=>fail(new Error(src));
                image.src = src;
            });
        const data = GLASS_DATA[theme], cached = this.glassMaps[theme];
        if (cached) return cached;
        const all = Promise.all([
            load(data.shade),
            load(data.back),
            load(data.map)
        ]);
        this.glassMaps[theme] = all;
        all.catch(()=>{
            if (this.glassMaps[theme] === all) delete this.glassMaps[theme];
        });
        return all;
    }
    glassPhoto(theme) {
        const photo = this.querySelector(GLASS_DATA[theme].image);
        return photo.decode().catch(()=>undefined).then(()=>photo);
    }
    glassExt(theme) {
        const ext = this.querySelector(GLASS_DATA[theme].ext);
        if (!ext || getComputedStyle(ext).display === 'none') return Promise.resolve(undefined);
        return ext.decode().catch(()=>undefined).then(()=>ext.naturalWidth ? ext : undefined);
    }
    wantExt() {
        const glass = this.glass, theme = this.glassTheme;
        if (!glass || !theme || this.extPending) return;
        this.extPending = true;
        this.glassExt(theme).then((ext)=>{
            this.extPending = false;
            if (!ext || this.glass !== glass || this.glassTheme !== theme) return;
            glass.setExt(ext);
            this.extTheme = theme;
            this.alignLight();
        }).catch(()=>{
            this.extPending = false;
        });
    }
    async loadGlass(forced) {
        const canvas = this.glassCanvas;
        if (!canvas || this.glass !== undefined || glassOff || !this.events || this.reduced || forced.matches) return;
        const nav = navigator;
        if (nav.connection?.saveData || !('WebGL2RenderingContext' in window)) {
            glassOff = true;
            return;
        }
        const material = this.dataset.material;
        if (!material || material === 'hc') {
            this.glassPending = true;
            return;
        }
        const low = matchMedia('(pointer:coarse)').matches || Math.min(screen.width, screen.height) < 700 || (nav.deviceMemory ?? 8) <= 4 || (navigator.hardwareConcurrency ?? 8) <= 4;
        this.glass = null;
        const theme = material === 'light' ? 'light' : 'dark';
        let loaded;
        try {
            loaded = await Promise.all([
                import('./sklo-svetlo.js'),
                this.glassMap(theme),
                this.glassPhoto(theme),
                this.glassExt(theme)
            ]);
        } catch  {
            this.glass = undefined;
            return;
        }
        try {
            const [{ createSvetlo }, [shade, back, map], photo, ext] = loaded;
            if (!this.events || glassOff || !photo.naturalWidth) {
                this.glass = undefined;
                return;
            }
            const fail = ()=>this.dropGlass(), broken = ()=>this.dropGlass(true);
            const data = GLASS_DATA[theme];
            this.glass = createSvetlo(canvas, {
                theme,
                photo,
                shade,
                back,
                map,
                ext,
                sphere: data.sphere,
                glint: data.glint,
                quality: low ? 'low' : 'high',
                onError: broken,
                onSlow: fail,
                onLost: ()=>this.glassLost(true),
                onRestored: ()=>this.glassLost(false)
            });
            if (!this.glass) {
                glassOff = true;
                return;
            }
            this.glassTheme = this.glassWant = theme;
            this.extTheme = ext ? theme : '';
            this.alignLight();
            this.syncGlass();
        } catch  {
            this.dropGlass();
        }
    }
    syncGlass() {
        const glass = this.glass;
        if (!glass) return;
        const material = this.dataset.material;
        if (this.reduced || material === 'hc' || !material) {
            glass.stop();
            delete this.dataset.glass;
            return;
        }
        const theme = material === 'light' ? 'light' : 'dark';
        if (theme !== this.glassTheme) {
            glass.stop();
            delete this.dataset.glass;
            if (this.glassWant !== theme) {
                this.glassWant = theme;
                Promise.all([
                    this.glassMap(theme),
                    this.glassPhoto(theme),
                    this.glassExt(theme)
                ]).then(([[shade, back, map], photo, ext])=>{
                    if (this.glass !== glass || this.glassWant !== theme || !photo.naturalWidth) return;
                    glass.setTheme(theme, photo, shade, back, map, GLASS_DATA[theme].sphere, GLASS_DATA[theme].glint, ext);
                    this.glassTheme = theme;
                    this.extTheme = ext ? theme : '';
                    this.alignLight();
                    this.syncGlass();
                }).catch(()=>{
                    this.glassWant = this.glassTheme;
                });
            }
            return;
        }
        this.glassWant = theme;
        glass.freeze(!this.enabled);
        if (this.visible && !document.hidden) {
            glass.start();
            if (this.dataset.glass !== 'on' && !this.glassWatch) {
                const from = glass.frames;
                const shown = ()=>{
                    this.glassWatch = 0;
                    if (this.glass !== glass) return;
                    if (glass.frames > from) {
                        this.dataset.glass = 'on';
                        this.writePose();
                        this.alignLight();
                    } else this.glassWatch = requestAnimationFrame(shown);
                };
                this.glassWatch = requestAnimationFrame(shown);
            }
        } else glass.stop();
    }
    glassLost(lost) {
        if (lost) {
            this.dataset.glassLost = '';
            delete this.dataset.glass;
            this.writePose();
        } else {
            delete this.dataset.glassLost;
            this.syncGlass();
        }
    }
    dropGlass(lost = false) {
        glassOff = true;
        const glass = this.glass;
        this.glass = null;
        if (lost) this.dataset.glassLost = '';
        delete this.dataset.glass;
        this.writePose();
        try {
            glass?.stop();
        } catch  {}
        window.setTimeout(()=>{
            try {
                glass?.dispose();
            } catch  {}
        }, lost ? 0 : 700);
    }
    mayMove() {
        return this.enabled && !this.reduced && this.visible && !document.hidden;
    }
    aim(x, y) {
        x = Math.max(-1, Math.min(1, x));
        y = Math.max(-1, Math.min(1, y));
        if (Math.abs(this.targetX - x) + Math.abs(this.targetY - y) < .004 && (x !== 0 || y !== 0)) return;
        this.targetX = x;
        this.targetY = y;
        if (!this.frame && (this.x !== x || this.y !== y)) this.frame = requestAnimationFrame(this.advance);
    }
    advance = (now)=>{
        this.frame = 0;
        if (!this.mayMove()) {
            this.neutral(true);
            return;
        }
        const dt = Math.min(80, now - (this.last || now - 22));
        this.last = now;
        const a = 1 - Math.exp(-dt / 100);
        this.x += (this.targetX - this.x) * a;
        this.y += (this.targetY - this.y) * a;
        if (Math.abs(this.x - this.targetX) + Math.abs(this.y - this.targetY) < .003) {
            this.x = this.targetX;
            this.y = this.targetY;
            this.last = 0;
        } else this.frame = requestAnimationFrame(this.advance);
        this.writePose();
    };
    writePose() {
        const live = this.dataset.glass === 'on' && !!this.glass;
        this.glass?.setTilt(this.x, this.y);
        this.style.setProperty('--rd-turn-x', live ? '0deg' : (-this.y * 3.2).toFixed(3) + 'deg');
        this.style.setProperty('--rd-turn-y', live ? '0deg' : (this.x * 4.6).toFixed(3) + 'deg');
        this.style.setProperty('--rd-tilt-x', this.x.toFixed(4));
        this.style.setProperty('--rd-tilt-y', this.y.toFixed(4));
        const mark = document.querySelector('.rd-brand-glass-symbol')?.style;
        if (mark) {
            mark.setProperty('--redimo-mark-rx', (-this.y * 10).toFixed(2) + 'deg');
            mark.setProperty('--redimo-mark-ry', (this.x * 13).toFixed(2) + 'deg');
        }
    }
    neutral(immediate = false) {
        clearTimeout(this.touchTimer);
        this.targetX = this.targetY = 0;
        this.glass?.releasePointer();
        if (immediate || !this.mayMove()) {
            if (this.frame) cancelAnimationFrame(this.frame);
            this.frame = this.last = 0;
            this.x = this.y = 0;
            this.writePose();
            return;
        }
        this.aim(0, 0);
    }
    disconnectedCallback() {
        this.events?.abort();
        this.events = undefined;
        this.view?.disconnect();
        this.imageSize?.disconnect();
        this.themes?.disconnect();
        this.neutral(true);
        clearTimeout(this.glassTimer);
        if (this.glassWatch) cancelAnimationFrame(this.glassWatch);
        this.glassWatch = 0;
        try {
            this.glass?.dispose();
        } catch  {}
        this.glass = undefined;
        delete this.dataset.glass;
    }
}
if (!customElements.get('redimo-optics')) customElements.define('redimo-optics', RedimoOptics);
