/*
 * Redimo – živé svetlo nad pôvodným obrazom sklenenej plastiky (WebGL2, jeden prechod, bez knižníc).
 *
 * Vzhľad dáva pôvodný (doostrený) obraz: v pokoji je výstup s obrazom zhodný. K obrazu patrí jeho
 * verzia „v tieni“ – tá istá ostrá kresba vlákien a hrán, len bez sústredeného svetla – a vrstva svetla
 * pozadia (opar za plastikou, kaustika na podlahe). Svetlo je bodový zdroj pred plastikou v mieste
 * ukazovateľa a pre každý bod obrazu sa počíta, či naň dopadá:
 *  - sklo: pás skla je doska so zaoblenou hranou (sklon povrchu je v mape odvodenej z obrazu) a vlákna
 *    ho robia hladkým pozdĺž a drsným naprieč. Odlesk vzniká tam, kde sklon povrchu smeruje svetlo
 *    do oka (zrkadlová podmienka v priestore sklonov, anizotropný lalok podľa smeru vlákien z obrazu).
 *    Kde svetlo dopadá, prechádza obraz z tieňa do plného svetla a kresba vlákien sa rozžiari;
 *    jemný reliéf vlákien (z jasu obrazu) dáva iskrenie na bokoch vlákien privrátených k svetlu;
 *  - guľa: je súmerná okolo osi pohľadu, preto sa jej svetlo (odraz okolia, sústredené svetlo na
 *    odvrátenej stene) otáča okolo stredu spolu so smerom svetla; záblesk sa kreslí v mieste odrazu;
 *  - podlaha: kaustika z obrazu sa premieta zo svetla cez plastiku – posúva sa na stranu odvrátenú
 *    od svetla a pri nižšom svetle sa predlžuje a slabne;
 *  - pozadie: opar a žiara z obrazu sa posúvajú proti pohybu svetla a pri svetle sa rozjasnia.
 * Zjednodušenia: sklo sa berie ako doska bez hĺbky, sklon povrchu a reliéf sú odhad z obrazu, lom
 * svetla vo vnútri skla sa nepočíta (kaustika je premietnutá kresba z obrazu, nie nový výpočet lomu).
 */
const PX = 390;                         // bodov obrazu na jednotku sveta; stred sveta leží v bode obrazu (1104, 880)
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

const VS = `#version 300 es
out vec2 vUv;
void main(){ vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2)); vUv = p; gl_Position = vec4(p*2. - 1., 0., 1.); }`;

const FS = `#version 300 es
precision highp float;
in vec2 vUv; out vec4 o;
uniform sampler2D uPhoto, uShade, uBack, uMap, uExt;
uniform vec3 uL, uL0, uSphCol, uField;
uniform vec4 uSphere, uBox;
uniform vec2 uTilt, uGlint, uOrigin, uPersp;
uniform float uRest, uI, uGlass, uSharp, uOrb, uFloor, uHaze, uWarm, uLod, uPx, uShadeK, uSlope, uBump, uExtOn, uExtGain;
const vec2 SZ = vec2(1672., 941.);
// pokračovanie vlákien: obrázok pokrýva x obrazu od −1344 po +256 bodov (v šírkach obrazu)
const float EXT_L = 1344./1672., EXT_R = 256./1672.;
const vec3 LW = vec3(.2126, .7152, .0722);
vec3 toSrgb(vec3 c){ c = clamp(c, 0., 1.); return mix(c*12.92, 1.055*pow(c, vec3(1./2.4)) - .055, step(vec3(.0031308), c)); }
// dlaždica atlasu máp (4 stĺpce × 2 riadky)
float tile(vec2 uv, float tx, float ty){ vec2 q = clamp(uv, vec2(.002), vec2(.998)); return texture(uMap, vec2((q.x + tx)*.25, (q.y + (1. - ty))*.5)).r; }
vec3 photo(vec2 uv){ return texture(uPhoto, uv, uLod).rgb; }
vec3 shade(vec2 uv){ return texture(uShade, uv, uLod).rgb; }
vec3 back(vec2 uv){ return texture(uBack, uv).rgb; }
vec2 world(vec2 uv){ return vec2((uv.x*SZ.x - 1104.)/390., (880. - (1. - uv.y)*SZ.y)/390.); }
vec2 uvOf(vec2 w){ return vec2((w.x*390. + 1104.)/SZ.x, 1. - (880. - w.y*390.)/SZ.y); }
float throwK(float y){ return min(1. + .9/pow(max(y, .15), 1.2), 1.9); }   // ako ďaleko za plastiku svetlo z výšky y vrhá

// Záver kreslenia, spoločný pre obraz aj plochu vľavo od neho. Vlákna pokračujú vľavo od obrazu a ich končeky v ľavom páse
// obrazu sú doplnené: samostatný obrázok s priehľadnosťou (násobený alfou, v hodnotách obrazovky) položený cez výsledok
// v tom istom náklone; pri svetle sa vlákna v jeho blízkosti rozžiaria. Úroveň zmenšenia je daná výslovne (obrázok má
// hustotu bodov obrazu), aby vzorkovanie nezáviselo od vetvenia. Nakoniec jemný šum proti pásom v tmavých prechodoch.
vec4 finish(vec3 shown, vec2 uvr, float moved){
  if (uExtOn > .5 && uvr.x < EXT_R && uvr.x > -EXT_L && uvr.y > 0. && uvr.y < 1.) {
    vec4 e = textureLod(uExt, vec2((uvr.x + EXT_L)/(EXT_L + EXT_R), uvr.y), max(0., log2(max(uPx, 1.)) + uLod));
    vec2 dE = uL.xy - world(uvr);
    float lit = exp(-dot(dE, dE)/.2)*moved*uI*uExtGain;
    shown = shown*(1. - min(1., e.a*(1. + .5*lit))) + min(e.rgb*(1. + lit), vec3(1.));
  }
  float nz = fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233)))*43758.5453);
  return vec4(shown + (nz - .5)/255., 1.);
}

void main(){
  // výrez plátna v obraze (plátno je zarovnané na celé body obrazovky) a náklon plastiky (jedno prevzorkovanie)
  vec2 v0 = vUv*uBox.xy + uBox.zw;
  vec2 q0 = v0 - uOrigin;
  float pz = 1. - .0803*uTilt.x*q0.x*uPersp.x - .0559*uTilt.y*q0.y*uPersp.y;
  vec2 uvr = uOrigin + vec2(q0.x*(1. + .0032*uTilt.x*uTilt.x), q0.y*(1. + .0016*uTilt.y*uTilt.y))/pz;   // aj mimo obrazu (vľavo od neho)
  vec2 uv = clamp(uvr, 0., 1.);

  vec3 P0 = photo(uv);                                        // obraz v plnom svetle
  float moved = 1. - uRest;
  // Vľavo od obrazu nie je čo osvetľovať: je tam plocha scény (pokojová farba okraja obrazu, nie tmavšia než uField)
  // a pokračovanie vlákien. Výpočet svetla na skle sa tam vynechá celý – plátno tam býva výrazne širšie než sám obraz.
  // (Bez toho by sa navyše osvetlený okrajový stĺpec obrazu rozťahoval doľava do vodorovných pruhov.)
  if (uvr.x < 0.) { o = finish(max(toSrgb(P0), uField), uvr, moved); return; }
  vec3 S = shade(uv);                                         // obraz v tieni
  vec3 Sb = textureLod(uShade, uv, 3.5).rgb;
  float lumS = dot(S, LW), lumb = dot(Sb, LW);
  float m = tile(uv, 0., 0.), f = tile(uv, 1., 0.), coh = tile(uv, 2., 0.);
  vec2 sl = vec2(tile(uv, 3., 0.), tile(uv, 2., 1.))*2. - 1.; sl.y = -sl.y;      // sklon povrchu (os y nahor)
  sl *= smoothstep(.02, .06, length(sl))*uSlope;
  float c2 = tile(uv, 0., 1.)*2. - 1., s2 = tile(uv, 1., 1.)*2. - 1.;
  float th = .5*atan(s2, c2); vec2 t = vec2(cos(th), -sin(th)), bb = vec2(-t.y, t.x);   // smer vlákna a smer naprieč
  vec2 P = world(uv);

  // zrkadlová podmienka: povrch so sklonom hv odráža svetlo z L presne do oka
  vec2 dxy = uL.xy - P; float d2 = dot(dxy, dxy), il = inversesqrt(d2 + uL.z*uL.z);
  vec3 wi = vec3(dxy, uL.z)*il;
  vec2 hv = wi.xy/(1. + wi.z);
  float near = uL.z*uL.z/(d2 + uL.z*uL.z);
  vec2 dl = sl - hv;
  float dT = dot(dl, t), dB = dot(dl, bb);
  float reach = exp(-(dT*dT/.3 + dB*dB/.25));                 // kam svetlo dosiahne (široký lalok)
  float aT = mix(.42, .3, coh);                               // povrch je hladký pozdĺž vlákien, drsný naprieč
  float lobe = exp(-(dT*dT/(aT*aT) + dB*dB/.15));             // zrkadlový odlesk (úzky lalok)
  // plastika ako celok je vypuklá: strana privrátená k svetlu je v plnom svetle, odvrátená v tieni
  vec3 dome = normalize(vec3((P - vec2(0., 1.1))/1.15, 1.));
  float side = smoothstep(-.05, .55, dot(dome, wi));
  float hit = max(clamp(reach*1.5, 0., 1.), side*.92);       // 0 tieň … 1 plné svetlo

  vec2 dS = (P - uSphere.xy)/uSphere.z; float rS = length(dS);
  float wS = smoothstep(1.035, 1., rS), wG = m*(1. - wS), wB = (1. - m)*(1. - wS);
  vec3 col = vec3(0.);

  // --- sklo ---
  if (wG > .003) {
    // hrana odvrátená od svetla. Voľné vlákna ju nemajú (značka v dlaždici 3,1 mimo gule; v guli je tam obálka jej
    // svetla): bledá tenká trubička pred svetlým pozadím by tieňom odvrátenej hrany dostala sivý fľak.
    float away = clamp(-dot(sl, hv)/(length(hv) + .08), 0., 1.)*(1. - tile(uv, 3., 1.)*step(1.2, rS));
    vec3 base = mix(S*(uShadeK*(1. - .4*away)), P0, hit*min(uGlass, 1.));
    float detail = clamp((lumS + .01)/(lumb + .01), 0., 3.);
    // jemný reliéf vlákien: jasná čiara je hrebeň, jej bok privrátený k svetlu zaiskrí
    vec2 st = bb/SZ*max(1., uPx);
    float la = log(dot(shade(uv + st), LW) + .02), lb = log(dot(shade(uv - st), LW) + .02);
    vec2 dl2 = dl - bb*((la - lb)*uBump);
    float dT2 = dot(dl2, t), dB2 = dot(dl2, bb);
    float spark = exp(-(dT2*dT2/(aT*aT) + dB2*dB2/.045));
    float nb = .3 + .7*sqrt(near);
    float gain = 1. + uGlass*nb*(4.6*lobe + uSharp*3.4*spark*(.2 + reach)*min(detail, 2.2));
    vec3 lit = base*gain + Sb*((gain - 1.)*.1);                // rozžiarená kresba a mäkká žiara okolo nej
    float gl = dot(lit, LW);
    lit = mix(lit, vec3(gl)*vec3(1., .985, .95), clamp((gain - 1.)*.12, 0., .75));   // silné svetlo je biele
    // teplý okraj odlesku (rozklad svetla): úzky pás tesne za hlavným odleskom
    vec2 dw = dl + hv/(length(hv) + .05)*.32;
    float wT = dot(dw, t), wBb = dot(dw, bb);
    float warm = exp(-(wT*wT/(aT*aT) + wBb*wBb/.014))*nb;
    lit += vec3(1., .5, .17)*(uWarm*warm*(.015 + lumS*1.5)*min(detail*detail, 4.));
    col += wG*lit;
  }

  // --- guľa: svetlo v nej sa otáča okolo stredu so smerom svetla ---
  vec2 a1 = uL.xy - uSphere.xy, a0 = uL0.xy - uSphere.xy;
  float dC = length(a1), d0 = length(a0);
  a1 += a0/d0*.12 + vec2(1e-5, 0.);                           // pri strede gule ostáva smer určený (nikdy nulový vektor)
  float ang = atan(a1.y, a1.x) - atan(a0.y, a0.x);
  float ga = atan(uGlint.y, uGlint.x) + ang;
  float rho = min(length(uGlint)*tanh(dC/.66)/tanh(d0/.66), .93);
  vec2 g = dS - vec2(cos(ga), sin(ga))*rho; float gd = dot(g, g);
  float nearS = uL.z*uL.z/(dC*dC + uL.z*uL.z), pw = .6 + .6*sqrt(nearS);
  if (wS > .003) {
    // obraz gule stojí; so svetlom sa otáča len obálka svetla v nej (sústredené svetlo na odvrátenej stene, odraz okolia)
    float ca = cos(ang), sa = sin(ang);
    vec2 q = vec2(ca*dS.x + sa*dS.y, -sa*dS.x + ca*dS.y);
    float env = exp2(3.*tile(uvOf(uSphere.xy + q*uSphere.z), 3., 1.));
    // svetlo v guli má vlastnú farbu (sústredené svetlo je tyrkysové), nie farbu miesta, kam práve dopadá
    vec3 sph = (S + mix(S, uSphCol*dot(S, LW), .65)*((env - 1.)*1.2))*mix(.92, 1.15, sqrt(nearS));
    float core = exp(-gd/.002)*6. + exp(-gd/.013)*.55;
    sph += (vec3(1., .98, .94)*core + vec3(1., .6, .28)*(exp(-gd/.05)*.3*uWarm))*pw*uI;
    col += wS*sph;
  }
  // lúče záblesku presahujú okraj gule (žiara v šošovke)
  {
    vec2 gr = vec2(g.x + g.y, g.x - g.y)*.7071;
    float rays = (exp(-abs(g.x)/.13)*exp(-g.y*g.y/.0004) + exp(-abs(g.y)/.13)*exp(-g.x*g.x/.0004))
      + .5*(exp(-abs(gr.x)/.085)*exp(-gr.y*gr.y/.0004) + exp(-abs(gr.y)/.085)*exp(-gr.x*gr.x/.0004));
    col += mix(vec3(1., .74, .46), vec3(1., .97, .92), exp(-gd/.006))*(rays*1.15 + exp(-gd/.06)*.1*(1. - wS))*pw*uI*moved*smoothstep(1.6, 1.1, rS);
  }

  // --- pozadie a podlaha ---
  if (wB > .003) {
    vec3 far0 = back(uv);
    vec3 halo = max(P0 - S - far0, 0.);                       // žiara hrany skla patrí k hrane, z ktorej vychádza
    vec3 bg = S + halo*(hit*smoothstep(1.3, 1.7, rS));
    // žiara za plastikou je svetlo, ktoré prešlo sklom: dopadá na stranu odvrátenú od svetla, preto sa celá
    // posúva proti svetlu a je jasnejšia za plastikou (pri pohľade od svetla) než pred ňou
    vec2 dL = uL.xy - uL0.xy, cM = vec2(0., 1.1), aw = cM - uL.xy; aw /= (length(aw) + .2);
    float beyond = smoothstep(-1., 1., dot(P - cM, aw)/1.4);
    vec3 Bw = back(uv + vec2(dL.x*.42, dL.y*.2)*390./SZ)*(mix(.4, 1.55, beyond) + .6*moved/(1. + d2/.4));
    // kaustika na podlahe: svetlo ju premieta cez plastiku na odvrátenú stranu
    float k1 = throwK(uL.y), k0 = throwK(uL0.y), sc = k0/k1, xb = .25;
    float sh = .38*((xb - uL.x)*(k1 - 1.) - (xb - uL0.x)*(k0 - 1.));
    vec3 Bf = back(uvOf(vec2(xb + (P.x - xb - sh)*mix(1., sc, .5), P.y*mix(1., sc, .35))))*(mix(1., sc, .5)*mix(.6, 1.35, beyond));
    // k okrajom obrazu presunuté svetlo slabne, aby obraz splýval s plochou stránky
    float edge = smoothstep(0., .07, uv.x)*smoothstep(0., .07, 1. - uv.x)*smoothstep(0., .09, 1. - uv.y);
    bg += mix(Bw*uHaze, Bf*uFloor, f)*edge;
    col += wB*bg;
  }
  // svetlo je pred plastikou: vidno ho ako drobný žiariaci bod s mäkkou žiarou. Na webe ho kreslí stránka
  // (Osvetlenie.astro), aby išiel s ukazovateľom nad všetkými prvkami aj mimo plastiky; tu je preto vypnutý (orb: 0).
  vec3 orb = vec3(1., .975, .93)*(exp(-d2/.00035)*2.2 + .035/(1. + d2/.004)) + vec3(.3, .52, 1.)*(.014/(1. + d2/.09));
  col += moved*uI*uOrb*orb;

  // mäkké rameno pri prepale (len vypočítané svetlo; obraz v pokoji ostáva nedotknutý)
  col = min(col, .9) + .1*(1. - exp(-max(col - .9, 0.)/.1));
  col = mix(col, P0, uRest);
  vec3 shown = toSrgb(col);
  // Pozadie obrazu nesmie byť tmavšie než plocha scény okolo neho: v tmavej expozícii je o 2 až 3 stupne tmavšie než vlastný
  // okraj obrazu, a keď vlákna pokračujú vľavo od obrazu, bolo by vidno jeho obdĺžnik (v pokoji aj pri svetle). Spodnou
  // hranicou pozadia je preto farba plochy (uField, hodnoty obrazovky); sklo, guľa ani nič svetlejšie sa nemení.
  shown = mix(shown, max(shown, uField), wB);
  o = finish(shown, uvr, moved);
}`;

function program(gl, vs, fs, name) {
  const mk = (type, src) => {
    const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(name + ': ' + gl.getShaderInfoLog(s));
    return s;
  };
  const p = gl.createProgram(), a = mk(gl.VERTEX_SHADER, vs), b = mk(gl.FRAGMENT_SHADER, fs);
  gl.attachShader(p, a); gl.attachShader(p, b); gl.linkProgram(p); gl.deleteShader(a); gl.deleteShader(b);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(name + ': ' + gl.getProgramInfoLog(p));
  const loc = {};
  return { p, u: n => (n in loc ? loc[n] : (loc[n] = gl.getUniformLocation(p, n))) };
}

const LIGHT_Z = .6;                     // svetlo leží pred plastikou (k divákovi)
// pokojová poloha svetla leží nad horným okrajom obrazu (ukazovateľ sa tam nedostane)
export const LOOK = {
  dark: { rest: [.6, 2.35, LIGHT_Z], intensity: 1, glass: 1, sharp: 1, orb: 0, floor: 1, haze: 1, warm: 1, shade: .85, slope: 1, bump: .45, sphere: [.2, 1.12, 2.05], ext: 1.7, field: [1 / 255, 5 / 255, 11 / 255] },
  light: { rest: [.6, 2.35, LIGHT_Z], intensity: .7, glass: .42, sharp: .7, orb: 0, floor: 0, haze: 0, warm: .25, shade: 1, slope: 1, bump: .45, sphere: [1, 1, 1], ext: 0, field: [0, 0, 0] },
};
// field = farba plochy scény pri okraji obrazu (hodnoty obrazovky): spodná hranica pozadia, keď plátno siaha vľavo od obrazu;
// nuly = bez hranice (svetlá expozícia ju nepotrebuje, jej pozadie sa od okraja nelíši viditeľne)
const NO_FIELD = [0, 0, 0];

/**
 * @param {HTMLCanvasElement} canvas
 * @param {{theme?:'dark'|'light', photo:HTMLImageElement, shade:HTMLImageElement, back:HTMLImageElement, map:HTMLImageElement, ext?:HTMLImageElement, sphere:number[], glint:number[],
 *   quality?:'high'|'low', scale?:number, lod?:number, allowSoftware?:boolean, onError?:(e:unknown)=>void, onSlow?:()=>void,
 *   onLost?:()=>void, onRestored?:()=>void}} opts
 *   photo = doostrený obraz, shade = obraz v tieni, back = vrstva svetla pozadia, map = atlas máp,
 *   ext = pokračovanie vlákien vľavo od obrazu (obrázok s priehľadnosťou; kreslí sa, keď plátno siaha vľavo od obrazu),
 *   sphere = [x, y, polomer] gule a glint = [x, y] jej záblesku v bodoch obrazu.
 */
export function createSvetlo(canvas, opts) {
  const low = opts.quality === 'low';
  const gl = canvas.getContext('webgl2', { antialias: false, alpha: false, depth: false, stencil: false, powerPreference: 'default', failIfMajorPerformanceCaveat: !opts.allowSoftware });
  if (!gl) return null;
  const state = {
    theme: LOOK[opts.theme] ? opts.theme : 'dark', light: [0, 0, 0], target: [0, 0, 0], tilt: [0, 0], tiltT: [0, 0], box: [1, 1, 0, 0], frame: [.66, .52, 1, .56], on: 0, held: false,
    ext: false, extShown: false,
    dirty: true, running: false, raf: 0, last: 0, lost: false, disposed: false, frames: 0, fixed: false, ema: 0, emaN: 0, slow: 0, wasDrawing: false,
  };
  state.light = LOOK[state.theme].rest.slice(); state.target = state.light.slice();

  let prog, vao, texPhoto, texShade, texBack, texMap, texExt, source = null;
  const build = () => {
    prog = program(gl, VS, FS, 'svetlo'); vao = gl.createVertexArray();
    texPhoto = gl.createTexture(); texShade = gl.createTexture(); texBack = gl.createTexture(); texMap = gl.createTexture(); texExt = gl.createTexture();
  };
  build();
  let sphere = [0, 1.37, .3], glint = [.5, .7];
  function upload(photo, shade, back, map, sph, gl0, ext) {
    source = [photo, shade, back, map, sph, gl0, ext];      // podklady sa držia pre obnovu po strate kontextu
    if (state.lost || gl.isContextLost()) return;           // bez kontextu sa nič nenahráva; urobí sa to po jeho obnove
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true); gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false); gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.NONE);
    const aniso = gl.getExtension('EXT_texture_filter_anisotropic');
    for (const [tex, img, fmt, mips] of [[texPhoto, photo, gl.SRGB8_ALPHA8, true], [texShade, shade, gl.SRGB8_ALPHA8, true], [texBack, back, gl.SRGB8_ALPHA8, false], [texMap, map, gl.RGBA8, false]]) {
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texImage2D(gl.TEXTURE_2D, 0, fmt, gl.RGBA, gl.UNSIGNED_BYTE, img);
      if (mips) gl.generateMipmap(gl.TEXTURE_2D);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, mips ? gl.LINEAR_MIPMAP_LINEAR : gl.LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      if (mips && aniso) gl.texParameterf(gl.TEXTURE_2D, aniso.TEXTURE_MAX_ANISOTROPY_EXT, 4);
    }
    // pokračovanie vlákien: farba násobená alfou (správne vyhladenie tenkých čiar), hodnoty obrazovky (bez prevodu)
    gl.bindTexture(gl.TEXTURE_2D, texExt);
    state.ext = !!(ext && ext.naturalWidth);
    if (state.ext) {
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, ext);
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
      gl.generateMipmap(gl.TEXTURE_2D);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      if (aniso) gl.texParameterf(gl.TEXTURE_2D, aniso.TEXTURE_MAX_ANISOTROPY_EXT, 4);
    } else {
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array(4));   // prázdny obrázok: nič sa nepridá
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    }
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
    sphere = [(sph[0] - 1104) / PX, (880 - sph[1]) / PX, sph[2] / PX];
    glint = [(gl0[0] - sph[0]) / sph[2], (sph[1] - gl0[1]) / sph[2]];       // poloha záblesku v obraze (polomery gule, y nahor)
    state.dirty = true; state.emaN = 0; state.slow = 0; state.wasDrawing = false;   // nahrávanie textúr sa do merania plynulosti nepočíta
  }
  upload(opts.photo, opts.shade, opts.back, opts.map, opts.sphere, opts.glint, opts.ext);

  function render() {
    if (state.lost || state.disposed) return;
    const look = LOOK[state.theme], L0 = look.rest, u = prog.u;
    gl.bindFramebuffer(gl.FRAMEBUFFER, null); gl.viewport(0, 0, canvas.width, canvas.height);
    gl.disable(gl.BLEND); gl.disable(gl.DEPTH_TEST);
    gl.useProgram(prog.p);
    [texPhoto, texShade, texBack, texMap, texExt].forEach((t, i) => { gl.activeTexture(gl.TEXTURE0 + i); gl.bindTexture(gl.TEXTURE_2D, t); });
    ['uPhoto', 'uShade', 'uBack', 'uMap', 'uExt'].forEach((n, i) => gl.uniform1i(u(n), i));
    gl.uniform1f(u('uExtOn'), state.ext && state.extShown ? 1 : 0); gl.uniform1f(u('uExtGain'), look.ext);
    gl.uniform3fv(u('uField'), state.extShown ? look.field : NO_FIELD);
    gl.uniform2fv(u('uTilt'), state.tilt); gl.uniform2fv(u('uGlint'), glint); gl.uniform4fv(u('uBox'), state.box);
    gl.uniform2f(u('uOrigin'), state.frame[0], state.frame[1]); gl.uniform2f(u('uPersp'), state.frame[2], state.frame[3]);
    gl.uniform1f(u('uLod'), opts.lod ?? -.5); gl.uniform1f(u('uPx'), 1672 * state.box[0] / canvas.width);
    gl.uniform3fv(u('uL'), state.light); gl.uniform3fv(u('uL0'), L0); gl.uniform3fv(u('uSphCol'), look.sphere); gl.uniform4f(u('uSphere'), sphere[0], sphere[1], sphere[2], 0);
    const dx = state.light[0] - L0[0], dy = state.light[1] - L0[1];
    // podiel pôvodného svetla obrazu: 1 v pokoji, 0 keď sa svetlo vzdiali od pokojovej polohy
    state.on = state.fixed ? 0 : 1 - Math.exp(-(dx * dx + dy * dy) / .09);
    gl.uniform1f(u('uRest'), 1 - state.on); gl.uniform1f(u('uI'), look.intensity);
    gl.uniform1f(u('uGlass'), look.glass); gl.uniform1f(u('uSharp'), look.sharp); gl.uniform1f(u('uOrb'), look.orb);
    gl.uniform1f(u('uFloor'), look.floor); gl.uniform1f(u('uHaze'), look.haze); gl.uniform1f(u('uWarm'), look.warm);
    gl.uniform1f(u('uShadeK'), look.shade); gl.uniform1f(u('uSlope'), look.slope); gl.uniform1f(u('uBump'), look.bump);
    gl.bindVertexArray(vao); gl.drawArrays(gl.TRIANGLES, 0, 3); gl.bindVertexArray(null);
    state.frames++;
  }

  function resize() {
    const r = canvas.getBoundingClientRect(), cssW = Math.max(1, r.width), cssH = Math.max(1, r.height);   // presný rozmer (aj zlomky bodu)
    // plátno má hustotu obrazovky (aj na telefónoch), najviac však o málo viac bodov, než má sám obraz
    let s = opts.scale || Math.min(window.devicePixelRatio || 1, 3);
    // strop sa počíta zo šírky samotného obrazu: plátno môže siahať aj vľavo od neho (pokračovanie vlákien) a obraz pritom nesmie stratiť ostrosť
    s = Math.min(s, (low ? 1700 : 2400) / (cssW / Math.max(1, state.box[0])), 4096 / cssW);
    const w = Math.max(2, Math.round(cssW * s)), h = Math.max(2, Math.round(cssH * s));
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; state.dirty = true; }
  }

  function tick(now) {
    state.raf = 0; if (!state.running || state.disposed) return;
    const dt = Math.min(.05, (now - (state.last || now)) / 1000 || .016); state.last = now;
    if (state.fixed || !state.held) state.target = LOOK[state.theme].rest.slice();   // bez ukazovateľa sa svetlo vráti do pokoja: výstup je pôvodný obraz
    const a = 1 - Math.exp(-dt / .13);
    let d = 0;
    for (let i = 0; i < 3; i++) { const s = (state.target[i] - state.light[i]) * a; state.light[i] += s; d += Math.abs(s); }
    for (let i = 0; i < 2; i++) { const s = (state.tiltT[i] - state.tilt[i]) * a; state.tilt[i] += s; d += Math.abs(s) * .2; }
    if (d <= 1e-5 && !state.dirty) {                        // ustálené: slučka zaspí, kým sa niečo nezmení
      state.light = state.target.slice(); state.tilt = state.tiltT.slice(); state.wasDrawing = false; state.last = 0; return;
    }
    resize(); state.dirty = false; render();
    // zariadenie nestíha (slabá grafika): keď je kreslenie pomalé súvisle dlhšie než asi dve sekundy, živé svetlo sa
    // vypne a ostane obraz. Krátke zadrhnutie (nahrávanie textúr, iná práca stránky) ho nevypne.
    if (state.wasDrawing) {
      const ms = dt * 1000; state.ema = state.emaN ? state.ema * .85 + ms * .15 : ms; state.emaN++;
      state.slow = state.emaN > 24 && state.ema > 36 ? state.slow + 1 : 0;
    }
    if (state.slow >= 40 && opts.onSlow) { state.emaN = 0; state.slow = 0; opts.onSlow(); return; }
    state.wasDrawing = true;
    state.raf = requestAnimationFrame(tick);
  }
  const wake = () => { if (state.running && !state.raf && !state.disposed) state.raf = requestAnimationFrame(tick); };

  // strata grafického kontextu (napr. po uspaní zariadenia): plátno sa skryje a po obnove sa všetko postaví znova
  const onLost = e => {
    e.preventDefault(); if (state.disposed) return;
    state.lost = true;
    if (opts.onLost) opts.onLost(); else if (opts.onError) opts.onError(new Error('webglcontextlost'));
  };
  const onRestored = () => {
    if (state.disposed) return;
    // Príznak straty sa ruší pred nahratím textúr: nahrávanie sa počas straty preskakuje, takže v opačnom poradí by sa
    // po obnove kreslilo s prázdnymi textúrami (čierne plátno namiesto obrazu).
    try { build(); state.lost = false; upload(...source); state.dirty = true; if (opts.onRestored) opts.onRestored(); wake(); }
    catch (e) { state.lost = true; if (opts.onError) opts.onError(e); }
  };
  canvas.addEventListener('webglcontextlost', onLost); canvas.addEventListener('webglcontextrestored', onRestored);

  const api = {
    /** Poloha ukazovateľa v normovaných súradniciach obrazu (x, y v rozsahu −1…1, y nahor; mimo obrazu aj viac). Svetlo ho sleduje, kým sa neuvoľní. */
    setPointer(nx, ny) {
      const pxX = (clamp(nx, -2.6, 1.5) * .5 + .5) * 1672, pxY = (1 - (clamp(ny, -1.3, 1.5) * .5 + .5)) * 941;
      state.target = [(pxX - 1104) / PX, clamp((880 - pxY) / PX, .12, 3.2), LIGHT_Z]; state.held = true; wake();
    },
    /** Ukazovateľ odišiel: svetlo sa vráti do pokojovej polohy. */
    releasePointer() { state.held = false; wake(); },
    /** Náklon plastiky (−1…1 v oboch osiach, y nadol ako na obrazovke); kreslí sa priamo v obraze, bez prevzorkovania vrstvou stránky. */
    setTilt(x, y) { state.tiltT = [clamp(x, -1, 1), clamp(y, -1, 1)]; wake(); },
    /** Stred náklonu v obraze (uv, y nahor) a rozmer obrazu v bodoch stránky delený 1400 (perspektíva náklonu). */
    setTiltFrame(cx, cy, pw, ph) { state.frame = [cx, cy, pw, ph]; state.dirty = true; wake(); },
    /** Výrez plátna v obraze: uv = poloha v plátne × (sx, sy) + (ox, oy). Slúži na zarovnanie plátna na celé body obrazovky.
        Plátno môže siahať vľavo od obrazu (ox < 0); s ext = true sa tam a v ľavom páse obrazu kreslí pokračovanie vlákien. */
    setBox(sx, sy, ox, oy, ext = false) { state.box = [sx, sy, ox, oy]; state.extShown = !!ext; state.dirty = true; wake(); },
    /** Okamžité nastavenie svetla a náklonu bez dobiehania (snímky, skúšky). */
    pose(light, tilt) { if (light) { state.target = light.slice(); state.light = light.slice(); state.held = true; } if (tilt) { state.tilt = tilt.slice(); state.tiltT = tilt.slice(); } state.dirty = true; wake(); },
    /** Pokračovanie vlákien dodané dodatočne (načíta sa až pri širokom rozložení, kde ho treba). */
    setExt(ext) { if (!source) return; source[6] = ext; upload(...source); wake(); },
    setTheme(name, photo, shade, back, map, sph, gl0, ext) { if (!LOOK[name]) return; state.theme = name; upload(photo, shade, back, map, sph, gl0, ext); if (state.fixed || !state.held) { state.light = LOOK[name].rest.slice(); state.target = state.light.slice(); } wake(); },
    /** Svetlo v pokoji: výstup je zhodný s pôvodným obrazom. */
    freeze(on) { state.fixed = !!on; if (on) { state.light = LOOK[state.theme].rest.slice(); state.target = state.light.slice(); state.tilt = [0, 0]; state.tiltT = [0, 0]; } state.dirty = true; wake(); },
    start() { if (!state.running) { state.running = true; state.last = 0; state.dirty = true; state.raf = requestAnimationFrame(tick); } },
    stop() { state.running = false; if (state.raf) cancelAnimationFrame(state.raf); state.raf = 0; },
    renderNow() { resize(); render(); },
    bench(n = 30) {
      const px4 = new Uint8Array(4), l0 = state.light.slice(); resize(); render();
      gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px4);
      const t0 = performance.now();
      for (let i = 0; i < n; i++) { state.light[0] = l0[0] + .002 * (i + 1); render(); }
      gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px4);
      state.light = l0; return (performance.now() - t0) / n;
    },
    get frames() { return state.frames; },
    get light() { return state.light.slice(); },
    get on() { return state.on; },
    look: LOOK,
    info: { low },
    dispose() {
      api.stop(); state.disposed = true;
      canvas.removeEventListener('webglcontextlost', onLost); canvas.removeEventListener('webglcontextrestored', onRestored);
      if (!state.lost) { for (const t of [texPhoto, texShade, texBack, texMap, texExt]) gl.deleteTexture(t); gl.deleteProgram(prog.p); gl.deleteVertexArray(vao); }
      source = null;
      const ext = gl.getExtension('WEBGL_lose_context'); if (ext) ext.loseContext();
    },
  };
  return api;
}
