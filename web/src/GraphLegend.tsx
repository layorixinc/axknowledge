import { COLOR } from "./graphStyle";

type Swatch = {
  label: string;
  fill: string;
  stroke: string;
  width?: number;
  dash?: string;
  double?: boolean;
};

const NODES: Swatch[] = [
  { label: "루트", fill: COLOR.teal, stroke: COLOR.tealDark },
  { label: "펼친 지식", fill: COLOR.tealTint, stroke: COLOR.teal, width: 2 },
  { label: "더 있음", fill: COLOR.tealTint, stroke: COLOR.teal, double: true },
  { label: "펼칠 수 있음", fill: COLOR.paper, stroke: COLOR.teal },
  { label: "선택", fill: COLOR.paper, stroke: COLOR.selected, width: 3 },
  { label: "엔티티", fill: COLOR.entity, stroke: COLOR.line, dash: "3 2" },
  { label: "삭제됨", fill: COLOR.paper, stroke: COLOR.deleted, dash: "3 2" },
];

function NodeSwatch({ s }: { s: Swatch }) {
  return (
    <svg width="22" height="14" viewBox="0 0 22 14" aria-hidden="true">
      <rect
        x="1.5"
        y="1.5"
        width="19"
        height="11"
        rx="3"
        fill={s.fill}
        stroke={s.stroke}
        strokeWidth={s.width ?? 1}
        strokeDasharray={s.dash}
      />
      {s.double && (
        <rect x="4" y="4" width="14" height="6" rx="2" fill="none" stroke={s.stroke} />
      )}
    </svg>
  );
}

function EdgeSwatch({ dashed, color }: { dashed?: boolean; color?: string }) {
  const stroke = color ?? (dashed ? COLOR.line : COLOR.teal);
  const arrow = !dashed || color;
  return (
    <svg width="26" height="14" viewBox="0 0 26 14" aria-hidden="true">
      <line
        x1="1"
        y1="7"
        x2={arrow ? 19 : 25}
        y2="7"
        stroke={stroke}
        strokeWidth="2"
        strokeDasharray={dashed ? "4 3" : undefined}
      />
      {arrow && <path d="M18 2.5L25 7L18 11.5Z" fill={stroke} />}
    </svg>
  );
}

export default function GraphLegend() {
  return (
    <ul className="gp-legend" aria-label="그래프 범례">
      {NODES.map((s) => (
        <li key={s.label}>
          <NodeSwatch s={s} />
          {s.label}
        </li>
      ))}
      <li>
        <EdgeSwatch />
        직접 연결
      </li>
      <li>
        <EdgeSwatch dashed />
        엔티티 소속(주체)
      </li>
      <li>
        <EdgeSwatch dashed color={COLOR.object} />
        엔티티 소속(대상 = 참조)
      </li>
    </ul>
  );
}
