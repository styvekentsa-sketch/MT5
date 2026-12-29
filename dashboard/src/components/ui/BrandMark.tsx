/**
 * Logo du bot : trait de prix montant terminé par un point vert (même dessin que public/logo.svg,
 * sans la tuile de fond, qui est fournie par le conteneur).
 */
export function BrandMark({ className = "size-5" }: { className?: string }) {
  return (
    <svg viewBox="96 112 320 288" className={className} aria-hidden>
      <polyline
        points="120,352 214,258 282,316 376,192"
        fill="none"
        stroke="var(--color-white)"
        strokeWidth="40"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx="376" cy="192" r="40" fill="var(--color-emerald-400)" />
    </svg>
  );
}
