export function Card({ title, subtitle, className = '', children }) {
  return (
    <section className={['card', className].filter(Boolean).join(' ')}>
      {title && <h2 className="card-title">{title}</h2>}
      {subtitle && <p className="card-subtitle">{subtitle}</p>}
      {children}
    </section>
  );
}
