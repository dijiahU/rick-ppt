/**
 * What happens after a brief is sent: four cards pegged to a line, in the order the work happens. Each carries
 * a small ink drawing of that step. The drawings share one stroke and four colours: ink, the red of a marking
 * pen, the wall's green and the notes' wheat.
 */
const INK='#2c2a26',RED='#b3261a',GREEN='#a9b79b',DEEP='#7d8f6c',WHEAT='#e6cda7',PAPER='#fffdf8';
const line={fill:'none',stroke:INK,strokeWidth:2,strokeLinecap:'round' as const,strokeLinejoin:'round' as const};
const drawings=[
 // 1 · research: pages gathered from different places, one looked at closely
 <g key="research" {...line}>
  <g transform="rotate(-7 60 62)"><rect x="28" y="38" width="64" height="46" rx="2" fill={PAPER}/><path d="M36 50h28M36 60h48M36 68h40"/></g>
  <g transform="rotate(6 140 62)"><rect x="108" y="38" width="64" height="46" rx="2" fill={PAPER}/><rect x="116" y="46" width="22" height="16" fill={WHEAT}/><path d="M144 50h20M144 58h16M116 72h48"/></g>
  <rect x="66" y="24" width="68" height="50" rx="2" fill={PAPER}/><rect x="74" y="32" width="52" height="20" fill={GREEN}/><path d="M74 60h40M74 67h28"/>
  <circle cx="128" cy="78" r="19" fill={PAPER} fillOpacity=".6" stroke={RED} strokeWidth="3"/><path d="M142 92l17 17" stroke={RED} strokeWidth="4.5"/>
 </g>,
 // 2 · the design sheet: what the page says, its main picture, the order it is read in
 <g key="plan" {...line}>
  <rect x="38" y="12" width="124" height="96" rx="2" fill={PAPER}/>
  <path d="M62 28h54" strokeWidth="4"/>
  <rect x="50" y="42" width="60" height="42" fill={WHEAT}/><path d="M50 42l60 42M110 42L50 84" strokeWidth="1.2"/>
  <path d="M122 48h28M122 58h28M122 68h18M50 96h74"/>
  <path d="M58 32Q62 44 70 52M92 66Q118 82 140 62" stroke={RED} strokeWidth="1.6" strokeDasharray="3 4"/>
  <g stroke="none" fill={RED}><circle cx="50" cy="28" r="8"/><circle cx="80" cy="62" r="8"/><circle cx="148" cy="56" r="8"/></g>
  <g stroke="none" fill={PAPER} fontSize="10" fontWeight="700" textAnchor="middle" fontFamily="Arial,sans-serif"><text x="50" y="31.6">1</text><text x="80" y="65.6">2</text><text x="148" y="59.6">3</text></g>
 </g>,
 // 3 · building: real shapes and a chart on the slide, one of them selected
 <g key="build" {...line}>
  <rect x="28" y="16" width="144" height="88" rx="2" fill={PAPER}/>
  <path d="M40 30h52" strokeWidth="4"/>
  <g stroke="none"><rect x="44" y="72" width="12" height="18" fill={GREEN}/><rect x="62" y="60" width="12" height="30" fill={GREEN}/><rect x="80" y="48" width="12" height="42" fill={DEEP}/></g><path d="M40 90h58"/>
  <rect x="116" y="46" width="40" height="30" fill={WHEAT}/>
  <rect x="110" y="40" width="52" height="42" stroke={RED} strokeWidth="1.4" strokeDasharray="3 3"/>
  <g fill={PAPER} stroke={RED} strokeWidth="1.4">{[[110,40],[162,40],[110,82],[162,82]].map(([x,y])=><rect key={`${x}-${y}`} x={x-3} y={y-3} width="6" height="6"/>)}</g>
  <path d="M150 68v22l5.5-5 4.2 9.4 4.4-2-4.2-9.2h7.4z" fill={INK} stroke={PAPER} strokeWidth="1.4"/>
 </g>,
 // 4 · review: someone else reads it with a red pen
 <g key="review" {...line}>
  <rect x="28" y="16" width="144" height="88" rx="2" fill={PAPER}/>
  <path d="M40 30h52" strokeWidth="4"/>
  <rect x="40" y="44" width="46" height="34" fill={GREEN}/>
  <path d="M100 48h56M100 58h56M100 68h40M40 90h80"/>
  <path d="M104 40c18-7 54-5 60 10 6 16-16 27-42 26-22-1-34-11-30-23 2-6 7-10 14-12" stroke={RED} strokeWidth="2.4"/>
  <path d="M132 86l9 9 19-23" stroke={RED} strokeWidth="4.5"/>
 </g>,
];
export default function StepCards({steps,details}:{steps:readonly string[];details:readonly string[]}){
 return <ol className="step-line">{steps.map((title,i)=><li key={i}>
  <span className="step-art"><svg viewBox="0 0 200 120" aria-hidden="true" focusable="false">{drawings[i%drawings.length]}</svg></span>
  <div className="step-body"><b>{i+1}</b><h4>{title}</h4><p>{details[i]}</p></div>
 </li>)}</ol>;
}
