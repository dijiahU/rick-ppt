/**
 * Afternoon light through a window, on the wall behind a section: six panes of warm light and, inside them, the
 * shadow of a houseplant that sways (`still` holds it). Decoration only; the section it sits in must be `isolation:isolate`.
 */
import './sunlight.css';
export default function Sunlight({side,still}:{side?:'left';still?:boolean}){
 return <div className={`sunlight${side?' is-left':''}${still?' is-still':''}`} aria-hidden="true"><div className="sun-leaves"><i/><i/></div></div>;
}
