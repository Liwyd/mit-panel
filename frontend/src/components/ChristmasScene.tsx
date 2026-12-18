import './ChristmasScene.css'

// Seeded details keep the painted needles and snow identical across renders.
function noise(n: number) {
    const x = Math.sin(n * 127.1 + 311.7) * 43758.5453
    return x - Math.floor(x)
}

const tiers = [
    { y: 87, w: 42, h: 63 },
    { y: 119, w: 65, h: 72 },
    { y: 157, w: 87, h: 79 },
    { y: 200, w: 110, h: 84 },
    { y: 246, w: 133, h: 92 },
    { y: 295, w: 153, h: 96 },
    { y: 345, w: 172, h: 104 },
    { y: 398, w: 188, h: 107 },
]

const baubles = [
    [-23, 137, 8, 0], [36, 166, 9, 1], [-58, 206, 11, 1],
    [13, 218, 10, 0], [73, 247, 12, 0], [-83, 280, 11, 0],
    [-24, 289, 13, 1], [49, 317, 12, 1], [-113, 344, 13, 1],
    [10, 359, 12, 0], [101, 385, 14, 0], [-70, 398, 14, 0],
    [-139, 441, 12, 0], [-18, 445, 15, 1], [62, 457, 12, 1],
]

const strings = [
    'M-43 150 Q-4 171 50 155',
    'M-72 190 Q-13 218 75 199',
    'M-101 239 Q-16 273 103 246',
    'M-124 290 Q-28 331 127 299',
    'M-146 345 Q-38 391 151 352',
    'M-168 401 Q-42 452 170 412',
    'M-180 454 Q-32 503 184 466',
]

function Tree() {
    return (
        <svg className="xmas-tree" viewBox="0 0 430 600" fill="none" xmlns="http://www.w3.org/2000/svg">
            <defs>
                <linearGradient id="xm-fir" x1="0" y1="0" x2="1" y2="1">
                    <stop stopColor="#51846c" /><stop offset=".32" stopColor="#255b47" />
                    <stop offset=".72" stopColor="#12392e" /><stop offset="1" stopColor="#09291f" />
                </linearGradient>
                <linearGradient id="xm-gold" x1="0" y1="0" x2="1" y2=".8">
                    <stop stopColor="#fff5c3" /><stop offset=".28" stopColor="#e9b65a" />
                    <stop offset=".52" stopColor="#a26324" /><stop offset=".76" stopColor="#f4cb70" /><stop offset="1" stopColor="#87511c" />
                </linearGradient>
                <radialGradient id="xm-red" cx=".28" cy=".2" r=".85">
                    <stop stopColor="#ffd5aa" /><stop offset=".17" stopColor="#ef6750" />
                    <stop offset=".42" stopColor="#bd272b" /><stop offset=".78" stopColor="#78151f" /><stop offset="1" stopColor="#4a1018" />
                </radialGradient>
                <radialGradient id="xm-bauble" cx=".28" cy=".2" r=".85">
                    <stop stopColor="#fffbd3" /><stop offset=".22" stopColor="#f0c469" />
                    <stop offset=".62" stopColor="#bd7e2c" /><stop offset="1" stopColor="#6d4119" />
                </radialGradient>
                <radialGradient id="xm-bulb">
                    <stop stopColor="#fffde1" /><stop offset=".23" stopColor="#ffdc84" stopOpacity=".95" />
                    <stop offset=".55" stopColor="#ffb238" stopOpacity=".38" /><stop offset="1" stopColor="#ff9a20" stopOpacity="0" />
                </radialGradient>
                <linearGradient id="xm-frost" x1="0" y1="0" x2="0" y2="1">
                    <stop stopColor="#fffef5" /><stop offset=".45" stopColor="#e4eee6" /><stop offset="1" stopColor="#9cbab0" stopOpacity=".38" />
                </linearGradient>
                <linearGradient id="xm-tree-snow-fade" gradientUnits="userSpaceOnUse" x1="0" x2="430">
                    <stop stopColor="white" stopOpacity="0" /><stop offset=".14" stopColor="white" />
                    <stop offset=".76" stopColor="white" /><stop offset="1" stopColor="white" stopOpacity="0" />
                </linearGradient>
                <mask id="xm-tree-snow-mask" maskUnits="userSpaceOnUse" x="0" y="0" width="430" height="600">
                    <rect width="430" height="600" fill="url(#xm-tree-snow-fade)" />
                </mask>
                <filter id="xm-tree-shadow" x="-35%" y="-20%" width="180%" height="150%">
                    <feGaussianBlur stdDeviation="9" />
                </filter>
            </defs>
            <ellipse cx="213" cy="555" rx="195" ry="25" fill="#183d35" opacity=".19" filter="url(#xm-tree-shadow)" />
            <g transform="translate(207 0) rotate(-14 0 505)">
                <path d="M-11 429 L-14 528 Q0 537 15 527 L10 429Z" fill="#694329" />
                {tiers.map(({ y, w, h }, tier) => (
                    <g key={y}>
                        <path d={`M0 ${y - 18} Q${w * .27} ${y + h * .30} ${w} ${y + h * .79}
                            Q${w * .95} ${y + h * .98} ${w * .69} ${y + h * .89}
                            L${w * .59} ${y + h * 1.02} L${w * .36} ${y + h * .94}
                            Q0 ${y + h * 1.13} ${-w * .4} ${y + h * .94}
                            L${-w * .65} ${y + h * 1.02} L${-w * .72} ${y + h * .9}
                            Q${-w * .97} ${y + h * .99} ${-w} ${y + h * .78}
                            Q${-w * .29} ${y + h * .3} 0 ${y - 18}Z`} fill="url(#xm-fir)" />
                        {Array.from({ length: 19 }, (_, j) => {
                            const side = j < 9 ? -1 : 1
                            const t = (j < 9 ? 9 - j : j - 9) / 9
                            const endX = side * w * (0.13 + .85 * t)
                            const endY = y + h * (.99 - .19 * t) + noise(tier * 70 + j) * 5
                            const startX = endX * .38
                            const startY = y + h * .38
                            return <g key={j}>
                                <path d={`M${startX} ${startY} Q${endX * .85} ${endY - 15} ${endX} ${endY}`}
                                    stroke="#548064" strokeWidth="1.5" opacity=".68" />
                                {Array.from({ length: 9 }, (_, k) => {
                                    const p = (k + 1) / 10
                                    const x = startX + (endX - startX) * p
                                    const yy = startY + (endY - startY) * p
                                    const len = (5 + noise(tier * 300 + j * 13 + k) * 8) * (w / 150 + .45)
                                    return <path key={k} d={`M${x} ${yy} q${side * len * .5} ${-len * .55} ${side * len} ${-len * .55}
                                        q${-side * len * .45} ${len * .25} ${-side * len} ${len * .55}
                                        M${x} ${yy} q${side * len * .55} ${len * .08} ${side * len * .72} ${len * .67}
                                        q${-side * len * .36} ${-len * .37} ${-side * len * .72} ${-len * .67}`}
                                        fill={['#629275', '#39775a', '#7b9970', '#174c37'][(j + k + tier) % 4]} opacity=".86" />
                                })}
                            </g>
                        })}
                        <path d={`M${-w * .91} ${y + h * .75} Q${-w * .67} ${y + h * .72} ${-w * .43} ${y + h * .48}
                            Q${-w * .16} ${y + h * .30} 0 ${y + h * .09}
                            Q${w * .24} ${y + h * .42} ${w * .54} ${y + h * .58}
                            Q${w * .29} ${y + h * .55} ${w * .13} ${y + h * .47}
                            Q${-w * .06} ${y + h * .58} ${-w * .24} ${y + h * .58}
                            Q${-w * .48} ${y + h * .8} ${-w * .65} ${y + h * .77}
                            Q${-w * .79} ${y + h * .85} ${-w * .91} ${y + h * .75}Z`}
                            fill="url(#xm-frost)" opacity={.36 + tier * .018} />
                    </g>
                ))}
                {strings.map((d, row) => <g key={d}>
                    <path d={d} stroke="#96672d" strokeWidth="2.1" />
                    {Array.from({ length: 7 + row * 2 }, (_, n) => {
                        const count = 7 + row * 2
                        const t = (n + .5) / count
                        const w = [47, 74, 102, 126, 149, 169, 182][row]
                        const y = [152, 195, 243, 294, 348, 405, 460][row] + Math.sin(t * Math.PI) * [11, 14, 17, 21, 24, 26, 28][row]
                        const x = -w + t * w * 2
                        return <g key={n} className="xmas-light" style={{ animationDelay: `${-noise(row * 20 + n) * 4}s` }}>
                            <circle cx={x} cy={y + 3} r="11" fill="url(#xm-bulb)" />
                            <ellipse cx={x} cy={y + 3} rx="2.3" ry="3.3" fill="#fff3bc" />
                        </g>
                    })}
                </g>)}
                {baubles.map(([x, y, r, color], i) => <g key={i}>
                    <path d={`M${x} ${y - r - 9} v7`} stroke="#d6b66e" strokeWidth="1" />
                    <rect x={x - r * .26} y={y - r - 3} width={r * .52} height="5" rx="1.2" fill="url(#xm-gold)" />
                    <circle cx={x} cy={y + 1} r={r + 1} fill="#071d15" opacity=".25" />
                    <circle cx={x} cy={y} r={r} fill={color ? 'url(#xm-bauble)' : 'url(#xm-red)'} />
                    <path d={`M${x - r * .65} ${y - r * .2} q1 -5 5 -6`} stroke="#fff9dc" strokeWidth="1.6" strokeLinecap="round" opacity=".7" />
                </g>)}
                <g transform="translate(0 60)">
                    <path d="M0 -34 L8 -11 L32 -10 L13 5 L20 28 L0 14 L-20 28 L-13 5 L-32 -10 L-8 -11Z" fill="url(#xm-gold)" stroke="#f8d77f" strokeWidth="1.5" />
                    <path d="M0 -34 V0 L8 -11 M32 -10 L0 0 L13 5 M20 28 L0 0 L0 14 M-20 28 L0 0 L-13 5 M-32 -10 L0 0 L-8 -11" stroke="#fff0b0" strokeWidth="1" opacity=".8" />
                    <circle r="3" fill="#fff2b0" />
                </g>
            </g>
            <g mask="url(#xm-tree-snow-mask)">
            <path d="M0 533 Q24 522 56 526 Q82 511 113 517 Q145 504 176 516 Q216 503 242 521 Q282 511 310 526 Q351 515 380 533 Q404 527 430 536 V600 H0Z" fill="url(#xm-frost)" />
            <path d="M0 546 Q40 531 83 538 T166 532 T252 539 T339 537 T430 546" stroke="#fff" strokeWidth="3" opacity=".65" />
            {Array.from({ length: 95 }, (_, i) => <circle key={i} cx={noise(i + 900) * 430}
                cy={557 + noise(i + 1200) * 40} r={.5 + noise(i + 1300) * 1.5} fill={i % 3 ? '#fff' : '#a9c5bb'} opacity=".65" />)}
            </g>
        </svg>
    )
}

function Sleigh() {
    return (
        <svg className="xmas-sleigh" viewBox="0 0 400 255" fill="none" xmlns="http://www.w3.org/2000/svg">
            <defs>
                <linearGradient id="xm-sleigh-red" x1="0" y1="0" x2=".2" y2="1">
                    <stop stopColor="#f27555" /><stop offset=".26" stopColor="#c93935" />
                    <stop offset=".62" stopColor="#922329" /><stop offset="1" stopColor="#551722" />
                </linearGradient>
                <linearGradient id="xm-sleigh-gold" x1="0" y1="0" x2="1" y2="1">
                    <stop stopColor="#fff3b7" /><stop offset=".24" stopColor="#e6b458" />
                    <stop offset=".5" stopColor="#a46a27" /><stop offset=".74" stopColor="#f7cf71" /><stop offset="1" stopColor="#946024" />
                </linearGradient>
                <linearGradient id="xm-sleigh-snow" x1="0" y1="0" x2="0" y2="1">
                    <stop stopColor="#fffef7" /><stop offset="1" stopColor="#b5cec4" />
                </linearGradient>
                <linearGradient id="xm-sleigh-snow-fade" gradientUnits="userSpaceOnUse" x1="0" x2="400">
                    <stop stopColor="white" stopOpacity="0" /><stop offset=".15" stopColor="white" />
                    <stop offset=".85" stopColor="white" /><stop offset="1" stopColor="white" stopOpacity="0" />
                </linearGradient>
                <mask id="xm-sleigh-snow-mask" maskUnits="userSpaceOnUse" x="0" y="0" width="400" height="255">
                    <rect width="400" height="255" fill="url(#xm-sleigh-snow-fade)" />
                </mask>
                <filter id="xm-sleigh-shadow" x="-40%" y="-80%" width="180%" height="260%">
                    <feGaussianBlur stdDeviation="7" />
                </filter>
            </defs>
            <ellipse cx="214" cy="226" rx="153" ry="14" fill="#17392e" opacity=".2" filter="url(#xm-sleigh-shadow)" />
            <g transform="rotate(12 205 145)">
                <path d="M92 179 L108 212 M250 171 L267 206 M69 215 Q52 207 59 194 Q63 188 70 191 Q76 196 70 200
                    M65 213 Q88 232 122 223 L281 200 Q320 194 327 171"
                    stroke="#855323" strokeWidth="7" strokeLinecap="round" />
                <path d="M69 215 Q91 227 122 220 L281 197 Q316 191 325 173" stroke="url(#xm-sleigh-gold)" strokeWidth="4" strokeLinecap="round" />
                <path d="M98 183 L112 210 M252 176 L267 204" stroke="url(#xm-sleigh-gold)" strokeWidth="5" />
                <g transform="rotate(-13 146 99)">
                    <rect x="101" y="58" width="50" height="48" rx="2" fill="#416e60" />
                    <path d="M101 63 L151 63 M110 58 V106 M143 58 V106" stroke="#799589" strokeWidth="1" opacity=".6" />
                    <path d="M123 58 H131 V106 H123Z M101 71 H151 V78 H101Z" fill="url(#xm-sleigh-gold)" />
                    <path d="M127 58 Q103 58 110 49 Q118 43 127 58 Q135 42 143 49 Q149 56 127 58" stroke="#eac679" strokeWidth="3" />
                </g>
                <g transform="rotate(9 189 89)">
                    <rect x="157" y="48" width="64" height="60" rx="2" fill="url(#xm-sleigh-red)" />
                    <path d="M185 48 H194 V108 H185Z M157 66 H221 V74 H157Z" fill="url(#xm-sleigh-gold)" />
                    <path d="M190 48 Q165 45 172 37 Q179 31 190 48 Q204 28 212 36 Q218 43 190 48" stroke="#eac679" strokeWidth="3" />
                </g>
                <g transform="rotate(16 238 102)">
                    <rect x="218" y="74" width="42" height="43" rx="2" fill="#ddad5c" />
                    <path d="M237 74 H243 V117 H237Z M218 85 H260 V91 H218Z" fill="#9d2829" />
                    <path d="M240 74 Q222 70 227 64 Q233 60 240 74 Q251 60 256 65 Q261 71 240 74" stroke="#a72c2b" strokeWidth="3" />
                </g>
                <path d="M57 89 Q44 75 50 60 Q55 46 69 49 Q79 52 75 62 Q71 70 63 65
                    Q63 95 104 112 Q175 141 251 108 Q285 95 299 71
                    Q305 58 317 59 Q329 61 327 74 Q325 83 317 82
                    Q307 153 261 177 Q220 197 132 190 Q77 186 63 144Z" fill="url(#xm-sleigh-red)" stroke="#74201e" strokeWidth="1.5" />
                <path d="M56 89 Q72 112 108 122 Q179 149 253 118 Q294 102 311 81" stroke="url(#xm-sleigh-gold)" strokeWidth="5" strokeLinecap="round" />
                <path d="M69 139 Q84 177 134 181 Q219 193 259 169 Q297 148 311 93" stroke="url(#xm-sleigh-gold)" strokeWidth="3" />
                <path d="M87 145 Q100 162 122 164 Q143 167 141 153 Q139 141 129 145 Q121 149 128 155
                    M143 165 Q162 174 180 158 Q194 143 204 151 Q214 159 203 164 Q194 167 192 159
                    M211 166 Q238 166 251 146 Q260 129 270 134 Q278 141 268 146"
                    stroke="url(#xm-sleigh-gold)" strokeWidth="2.8" strokeLinecap="round" />
                <path d="M63 65 Q59 92 83 106 M317 82 Q309 117 297 133" stroke="#ffd889" strokeWidth="3" strokeLinecap="round" />
                <path d="M80 106 Q96 110 110 116 Q125 120 135 118 Q147 118 155 124 Q166 127 179 124
                    Q193 122 208 125 Q220 126 237 118 Q249 115 256 115 Q238 131 212 134
                    Q144 145 99 122Z" fill="url(#xm-sleigh-snow)" />
                <circle cx="64" cy="56" r="4" fill="url(#xm-sleigh-gold)" />
                <circle cx="317" cy="68" r="4" fill="url(#xm-sleigh-gold)" />
            </g>
            <g mask="url(#xm-sleigh-snow-mask)">
            <path d="M18 224 Q47 216 75 224 Q95 216 123 223 Q157 215 186 224 Q221 215 250 221
                Q280 214 307 221 Q338 213 360 223 Q377 218 400 226 V255 H0 V235Z" fill="url(#xm-sleigh-snow)" />
            <path d="M4 237 Q42 225 78 232 T154 230 T230 230 T309 229 T398 237" stroke="#fff" strokeWidth="2.5" opacity=".7" />
            {Array.from({ length: 55 }, (_, i) => <circle key={i} cx={noise(i + 1800) * 400} cy={234 + noise(i + 1900) * 20}
                r={.5 + noise(i + 2000) * 1.3} fill={i % 3 ? '#fff' : '#a6c1b6'} opacity=".7" />)}
            </g>
        </svg>
    )
}

/** Decorative artwork anchored to the viewport edges. */
export function ChristmasScene() {
    return <div className="xmas-scene" aria-hidden="true"><Tree /><Sleigh /></div>
}
