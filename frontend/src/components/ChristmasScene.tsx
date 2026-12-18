import './ChristmasScene.css'

// Miniature enamel and gilded ornaments, drawn in their own small display spaces.
function MiniTree() {
    const lights = [
        [67, 55], [87, 67], [56, 81], [77, 89], [101, 96],
        [44, 108], [65, 117], [90, 119], [114, 125],
        [34, 137], [54, 147], [78, 149], [103, 151], [125, 146],
    ]
    return <svg className="xmas-tree" viewBox="0 0 160 200" fill="none">
        <defs>
            <radialGradient id="mini-fir" cx=".28" cy=".22" r=".92">
                <stop stopColor="#a1c49b" /><stop offset=".24" stopColor="#4d9066" />
                <stop offset=".53" stopColor="#226343" /><stop offset=".79" stopColor="#12432e" /><stop offset="1" stopColor="#082c22" />
            </radialGradient>
            <linearGradient id="mini-gold" x1="0" y1="0" x2="1" y2="1">
                <stop stopColor="#fff4c4" /><stop offset=".24" stopColor="#efc66c" />
                <stop offset=".5" stopColor="#ad7024" /><stop offset=".72" stopColor="#f9d681" /><stop offset="1" stopColor="#82501c" />
            </linearGradient>
            <radialGradient id="mini-red" cx=".28" cy=".2" r=".85">
                <stop stopColor="#ffe1b6" /><stop offset=".18" stopColor="#f96a54" /><stop offset=".48" stopColor="#c72931" />
                <stop offset=".8" stopColor="#801924" /><stop offset="1" stopColor="#4c1220" />
            </radialGradient>
            <radialGradient id="mini-pearl" cx=".27" cy=".18" r=".85">
                <stop stopColor="#fffce1" /><stop offset=".25" stopColor="#f9d27f" /><stop offset=".64" stopColor="#bd8034" /><stop offset="1" stopColor="#70431d" />
            </radialGradient>
            <radialGradient id="mini-glow">
                <stop stopColor="#fffbe0" /><stop offset=".2" stopColor="#ffe6a1" stopOpacity=".9" />
                <stop offset=".55" stopColor="#ffba45" stopOpacity=".3" /><stop offset="1" stopColor="#ffac33" stopOpacity="0" />
            </radialGradient>
            <radialGradient id="mini-snow" cx=".4" cy=".2" r=".8">
                <stop stopColor="#fffef5" /><stop offset=".45" stopColor="#e9f1ed" /><stop offset=".8" stopColor="#aabfbd" /><stop offset="1" stopColor="#728f90" stopOpacity="0" />
            </radialGradient>
            <radialGradient id="mini-shadow">
                <stop stopColor="#102d25" stopOpacity=".45" /><stop offset="1" stopColor="#102d25" stopOpacity="0" />
            </radialGradient>
        </defs>
        <ellipse cx="81" cy="188" rx="72" ry="11" fill="url(#mini-shadow)" />
        <path d="M12 184 Q22 174 40 177 Q53 169 71 174 Q92 168 111 176 Q136 174 150 186 Q132 195 82 195 Q29 195 12 184" fill="url(#mini-snow)" />
        <g transform="rotate(-9 80 175)">
            <path d="M73 151 L71 180 Q80 185 88 179 L85 150Z" fill="#79502b" />
            {[
                'M80 91 Q68 124 25 153 Q15 161 23 166 Q45 176 77 166 Q99 176 134 165 Q143 160 133 153 Q101 132 80 91Z',
                'M80 66 Q69 92 36 122 Q26 132 35 136 Q53 144 77 134 Q96 143 122 135 Q132 131 122 122 Q93 100 80 66Z',
                'M80 44 Q70 68 47 91 Q39 100 47 104 Q62 111 78 102 Q96 110 112 104 Q121 100 112 91 Q91 69 80 44Z',
                'M80 29 Q72 47 58 64 Q52 72 59 75 Q70 81 80 73 Q93 80 101 75 Q107 71 100 63 Q87 48 80 29Z',
            ].map((d, i) => <g key={d}>
                <path d={d} transform="translate(0 2.5)" fill="#0c3528" opacity=".8" />
                <path d={d} fill="url(#mini-fir)" />
                <path d={[
                    'M29 155 Q57 134 75 110 M42 162 Q60 149 70 130 M92 133 Q105 153 126 158',
                    'M41 126 Q63 104 74 84 M91 102 Q102 119 117 127',
                    'M52 94 Q69 76 76 57 M90 70 Q98 88 108 95',
                    'M63 66 Q74 50 79 38',
                ][i]} stroke="#a3c893" strokeWidth="2" strokeLinecap="round" opacity=".53" />
                <path d={[
                    'M24 161 Q46 170 76 160 Q105 171 136 160',
                    'M35 131 Q54 138 77 128 Q99 139 124 130',
                    'M47 100 Q64 106 79 97 Q97 107 113 99',
                    'M59 72 Q70 76 80 69 Q92 77 101 71',
                ][i]} stroke="#184c35" strokeWidth="2" opacity=".7" />
            </g>)}
            <path d="M58 78 Q77 88 101 79 M43 104 Q72 119 116 105 M28 135 Q72 154 131 136 M24 158 Q68 173 135 157"
                stroke="#d3a553" strokeWidth="1.7" strokeLinecap="round" />
            {lights.map(([x, y], i) => <g key={i} className="mini-light" style={{ animationDelay: `${-(i % 7) * .43}s` }}>
                <circle cx={x} cy={y} r="7" fill="url(#mini-glow)" />
                <circle cx={x} cy={y} r="1.7" fill="#fff3bc" />
            </g>)}
            {[[65, 69, 4], [91, 87, 4.7], [53, 105, 5], [80, 112, 5.7], [107, 120, 5],
                [39, 136, 5.5], [66, 143, 6], [99, 145, 6], [121, 152, 4.7]].map(([x, y, r], i) =>
                <g key={i}>
                    <rect x={x - 1.5} y={y - r - 2} width="3" height="3" rx=".7" fill="url(#mini-gold)" />
                    <circle cx={x} cy={y + 1} r={r + .5} fill="#0b3025" opacity=".45" />
                    <circle cx={x} cy={y} r={r} fill={i % 3 ? 'url(#mini-red)' : 'url(#mini-pearl)'} />
                </g>)}
            <g className="mini-star">
                <path d="M80 9 L83.5 18 L93 18.5 L85.5 25 L88 34 L80 29 L72 34 L74.5 25 L67 18.5 L76.5 18Z"
                    fill="url(#mini-gold)" stroke="#ffdf91" strokeWidth="1" strokeLinejoin="round" />
                <path d="M80 9 V23 L83.5 18 M93 18.5 L80 23 L85.5 25 M88 34 L80 23 V29 M72 34 L80 23 L74.5 25"
                    stroke="#fff0b0" strokeWidth=".8" />
            </g>
        </g>
        <path d="M15 185 Q31 180 47 184 Q67 174 86 180 Q106 177 126 185 Q138 182 148 187 Q108 194 64 191 Q32 192 15 185"
            fill="url(#mini-snow)" />
        <path d="M31 184 Q44 181 58 184 M89 183 Q104 181 117 184" stroke="#fff" strokeWidth="1.7" strokeLinecap="round" opacity=".8" />
    </svg>
}

function MiniSleigh() {
    return <svg className="xmas-sleigh" viewBox="0 0 170 115" fill="none">
        <defs>
            <linearGradient id="mini-sleigh-body" x1="0" y1="0" x2=".2" y2="1">
                <stop stopColor="#ff9971" /><stop offset=".22" stopColor="#e74a42" /><stop offset=".53" stopColor="#b22730" />
                <stop offset=".8" stopColor="#781925" /><stop offset="1" stopColor="#4e1220" />
            </linearGradient>
            <linearGradient id="mini-sleigh-gold" x1="0" y1="0" x2="1" y2="1">
                <stop stopColor="#fff5c3" /><stop offset=".26" stopColor="#edc574" /><stop offset=".52" stopColor="#ad7129" />
                <stop offset=".73" stopColor="#f8d67f" /><stop offset="1" stopColor="#85501d" />
            </linearGradient>
            <linearGradient id="mini-box-green" x1="0" y1="0" x2="1" y2="1">
                <stop stopColor="#8aba99" /><stop offset=".5" stopColor="#39795b" /><stop offset="1" stopColor="#154936" />
            </linearGradient>
        </defs>
        <ellipse cx="85" cy="103" rx="78" ry="10" fill="url(#mini-shadow)" />
        <path d="M7 101 Q23 92 44 96 Q66 89 92 95 Q122 90 142 96 Q157 95 166 102 Q143 111 88 110 Q31 112 7 101"
            fill="url(#mini-snow)" />
        <g transform="rotate(8 85 77)">
            <path d="M40 77 L46 94 M114 73 L123 93 M26 93 Q21 88 25 85 Q29 82 32 86
                M26 93 Q35 101 51 98 L132 91 Q149 90 153 79" stroke="#88521f" strokeWidth="5" strokeLinecap="round" />
            <path d="M40 77 L47 93 M114 73 L123 91 M27 93 Q35 99 51 96 L132 89 Q148 88 152 79"
                stroke="url(#mini-sleigh-gold)" strokeWidth="3" strokeLinecap="round" />
            <g className="mini-gift">
                <path d="M48 30 L66 26 L78 32 L61 37Z" fill="#a3c6a4" />
                <path d="M48 30 L61 37 V54 L48 47Z" fill="#4a8d69" />
                <path d="M61 37 L78 32 V49 L61 54Z" fill="url(#mini-box-green)" />
                <path d="M54 33 L58 35 V52 L54 50Z M65 36 L69 35 V51 L65 52Z M52 29 L56 28 L69 34 L65 35Z"
                    fill="url(#mini-sleigh-gold)" />
                <path d="M60 29 Q47 28 51 24 Q55 21 60 29 Q66 19 70 23 Q73 27 60 29"
                    stroke="url(#mini-sleigh-gold)" strokeWidth="2" strokeLinecap="round" />
            </g>
            <g>
                <path d="M73 20 L91 16 L106 22 L88 28Z" fill="#ff9875" />
                <path d="M73 20 L88 28 V48 L73 41Z" fill="#d9423b" />
                <path d="M88 28 L106 22 V42 L88 48Z" fill="url(#mini-sleigh-body)" />
                <path d="M79 23 L83 25 V45 L79 43Z M94 26 L98 25 V45 L94 46Z M78 19 L82 18 L99 24 L95 26Z"
                    fill="url(#mini-sleigh-gold)" />
                <path d="M89 18 Q75 17 79 12 Q84 9 89 18 Q95 8 100 12 Q103 16 89 18"
                    stroke="url(#mini-sleigh-gold)" strokeWidth="2" strokeLinecap="round" />
            </g>
            <path d="M20 38 Q13 32 16 25 Q19 20 24 22 Q29 24 26 29 Q24 32 21 29
                Q23 43 43 49 Q84 64 120 44 Q137 37 143 27 Q147 21 151 25 Q156 29 151 34
                Q146 62 130 74 Q113 87 62 82 Q34 81 26 64Z"
                fill="url(#mini-sleigh-body)" stroke="#8b2928" strokeWidth="1" />
            <path d="M20 35 Q28 47 46 51 Q86 64 122 46 Q139 38 146 29"
                stroke="url(#mini-sleigh-gold)" strokeWidth="3.2" strokeLinecap="round" />
            <path d="M30 62 Q38 77 65 78 Q110 84 128 71 Q142 58 147 36"
                stroke="url(#mini-sleigh-gold)" strokeWidth="1.8" strokeLinecap="round" />
            <path d="M40 62 Q50 75 62 70 Q68 66 64 62 Q60 59 57 64 M68 71 Q79 77 90 67 Q98 60 102 65 Q105 70 98 72
                M107 71 Q121 70 127 59 Q132 52 135 56"
                stroke="url(#mini-sleigh-gold)" strokeWidth="1.9" strokeLinecap="round" />
            <path d="M35 45 Q46 47 55 51 Q65 53 73 52 Q84 51 94 55 Q106 55 119 48 Q109 58 91 60 Q58 61 35 45"
                fill="url(#mini-snow)" />
            <circle cx="21" cy="25" r="2.8" fill="url(#mini-sleigh-gold)" />
            <circle cx="149" cy="28" r="2.8" fill="url(#mini-sleigh-gold)" />
            <path className="mini-glint" d="M119 49 l1 -4 1 4 4 1 -4 1 -1 4 -1 -4 -4 -1Z" fill="#fff4cc" />
        </g>
    </svg>
}

/** Small decorative ornaments at the lower corners of the login screen. */
export function ChristmasScene() {
    return <div className="xmas-scene" aria-hidden="true"><MiniTree /><MiniSleigh /></div>
}
