import type { HTMLAttributes, ReactNode } from "react";
import "./Card.css";

export interface CardProps extends Omit<HTMLAttributes<HTMLDivElement>, "title"> {
  title?: ReactNode;
  children: ReactNode;
}

/** A section/card layout primitive -- the building block the 6B screens lay their content in. */
export function Card({ title, className, children, ...rest }: CardProps) {
  const classes = ["vaani-card", className].filter(Boolean).join(" ");
  return (
    <section className={classes} {...rest}>
      {title !== undefined && <h2 className="vaani-card__title">{title}</h2>}
      <div className="vaani-card__body">{children}</div>
    </section>
  );
}
