import { Calculator, Info } from 'lucide-react';
import { useState } from 'react';
import { FIXED_SLOT_MIN, predictRoomDuration } from '../../data/simulation';
import { cn, fixed } from '../../lib/format';
import type { ElectiveProtocolId, Mobility } from '../../types';
import { Card, CardHeader, Segmented, Toggle } from '../layout/primitives';

const ITEM_COLOR: Record<string, string> = {
  base: '#007AFF',
  positioning: '#60A5FA',
  mobility: '#A78BFA',
  contrast: '#0891B2',
  isolation: '#F59E0B',
  turnover: '#94A3B8',
};

export function ServicePredictor() {
  const [protocol, setProtocol] = useState<ElectiveProtocolId>('abdomen');
  const [contrast, setContrast] = useState(true);
  const [mobility, setMobility] = useState<Mobility>('stretcher');
  const [isolation, setIsolation] = useState(false);
  const [prepBay, setPrepBay] = useState(true);
  const p = predictRoomDuration({ protocol, contrast, mobility, isolation, prepBay });
  const scale = Math.max(p.rangeHigh, FIXED_SLOT_MIN) * 1.08;
  const over = p.deltaVsSlot > 0;

  return (
    <Card className="flex h-full flex-col p-5">
      <CardHeader icon={Calculator} tone="teal" title="Service-Time Predictor" thai="ทำนายเวลาใช้ห้อง" subtitle="Explainable additive model — updates instantly." />

      <div className="mt-4 space-y-3">
        <div>
          <div className="mb-1 text-[12px] font-medium text-muted">Protocol</div>
          <Segmented full size="sm" label="Protocol" value={protocol} onChange={setProtocol} options={[
            { value: 'brain', label: 'Brain' },
            { value: 'chest', label: 'Chest' },
            { value: 'abdomen', label: 'Abdomen' },
            { value: 'cta', label: 'CTA' },
          ]} />
        </div>
        <div>
          <div className="mb-1 text-[12px] font-medium text-muted">Contrast</div>
          <Segmented full size="sm" label="Contrast" value={contrast ? 'iv' : 'nc'} onChange={(v) => setContrast(v === 'iv')} options={[
            { value: 'nc', label: 'Non-Contrast' },
            { value: 'iv', label: 'IV Contrast' },
          ]} />
        </div>
        <div>
          <div className="mb-1 text-[12px] font-medium text-muted">Mobility</div>
          <Segmented full size="sm" label="Mobility" value={mobility} onChange={setMobility} options={[
            { value: 'ambulatory', label: 'OPD Walk-in' },
            { value: 'stretcher', label: 'IPD Stretcher' },
            { value: 'icu', label: 'ICU' },
          ]} />
        </div>
        <div>
          <div className="mb-1 text-[12px] font-medium text-muted">Infection Control</div>
          <Segmented full size="sm" label="Infection control" value={isolation ? 'iso' : 'std'} onChange={(v) => setIsolation(v === 'iso')} options={[
            { value: 'std', label: 'Standard' },
            { value: 'iso', label: 'Isolation Room' },
          ]} />
        </div>
        <Toggle checked={prepBay} onChange={setPrepBay} label="IV placed in Prep Bay" description={contrast ? 'Off adds in-room IV cannulation to room time.' : 'No effect for non-contrast studies.'} />
      </div>

      <div className="mt-5 rounded-2xl bg-gradient-to-br from-sky-50 to-cyan-50 p-4 ring-1 ring-inset ring-primary/10">
        <div className="flex items-end justify-between gap-3">
          <div>
            <div className="text-[12px] font-medium text-muted">Predicted room occupancy</div>
            <div className="num text-[36px] font-semibold leading-none tracking-[-0.03em] text-ink">
              {fixed(p.totalRoomMin)}
              <span className="ml-1 text-[15px] font-medium text-muted">min</span>
            </div>
            <div className="num mt-1 text-[11.5px] text-muted">
              Range {fixed(p.rangeLow)}–{fixed(p.rangeHigh)} min (P10–P90)
            </div>
          </div>
          <div className="text-right">
            <div className={cn('num inline-flex rounded-full px-2.5 py-1 text-[12.5px] font-semibold', over ? 'bg-warning/10 text-amber-700' : 'bg-success/10 text-success')}>
              {over ? '+' : '−'}
              {fixed(Math.abs(p.deltaVsSlot))} min vs 15-min slot
            </div>
            <div className="num mt-1 text-[11.5px] text-muted">
              Scan only {fixed(p.scanOnlyMin)} min · {((p.scanOnlyMin / p.totalRoomMin) * 100).toFixed(0)}% of room time
            </div>
          </div>
        </div>

        <div className="relative mt-4 h-4 overflow-hidden rounded-md bg-white/70" role="img" aria-label="Room time breakdown versus fixed slot">
          {p.items.map((it, idx) => {
            const offset = p.items.slice(0, idx).reduce((a, x) => a + x.minutes, 0);
            return it.minutes > 0 ? <div key={it.key} className="absolute inset-y-0 transition-all duration-300" style={{ left: `${(offset / scale) * 100}%`, width: `${(it.minutes / scale) * 100}%`, backgroundColor: ITEM_COLOR[it.key] }} title={`${it.label}: ${it.minutes.toFixed(1)} min`} /> : null;
          })}
          <div className="absolute inset-y-[-2px] w-0.5 bg-ink" style={{ left: `${(FIXED_SLOT_MIN / scale) * 100}%` }} />
        </div>
        <div className="mt-1 text-right text-[10.5px] text-muted">black marker = fixed 15-min slot</div>
      </div>

      <ul className="mt-4 space-y-1.5">
        {p.items.map((it) => (
          <li key={it.key} className="flex items-center gap-2.5 text-[12.5px]">
            <span className="h-2.5 w-2.5 shrink-0 rounded-sm" style={{ backgroundColor: ITEM_COLOR[it.key] }} />
            <span className="min-w-0 flex-1">
              <span className="font-medium text-ink">{it.label}</span>
              <span className="block truncate text-[11px] text-muted">{it.note}</span>
            </span>
            <span className={cn('num shrink-0 font-semibold', it.minutes > 0 ? 'text-ink' : 'text-subtle')}>+{fixed(it.minutes)} m</span>
          </li>
        ))}
      </ul>
      <div className="mt-3 rounded-xl bg-canvas px-3 py-2 font-mono text-[11px] leading-relaxed text-ink-2">
        room = positioning {fixed(p.positioningMin)} + mobility {fixed(p.mobilityImpactMin)} + contrast {fixed(p.contrastImpactMin)} + isolation {fixed(p.isolationImpactMin)} + scan {fixed(p.baseProtocolMin)} + turnover {fixed(p.turnoverMin)}
      </div>
      <p className="mt-3 flex items-start gap-1.5 text-[11.5px] leading-snug text-muted">
        <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
        AI-assisted prototype using transparent coefficients. Not a trained or clinically validated AI model. External prep (check-in, eGFR, Prep-Bay IV) is excluded from room time.
      </p>
    </Card>
  );
}
