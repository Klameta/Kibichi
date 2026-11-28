import { forwardRef, type HTMLAttributes } from "react";
import { cn } from "./utils";

export const Card = forwardRef<HTMLElement, HTMLAttributes<HTMLElement>>(
  function Card({ className, ...props }, ref) {
    return (
      <article
        ref={ref}
        data-slot="card"
        className={cn("ui-card", className)}
        {...props}
      />
    );
  },
);
Card.displayName = "Card";

export function CardContent({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div data-slot="card-content" className={cn("ui-card-content", className)} {...props} />;
}
