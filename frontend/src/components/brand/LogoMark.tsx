import Image from "next/image";

import { cn } from "@/lib/cn";

const LOGO_SRC = "/brand/sunset-group-emblem.png";

/** Sunset Group emblem (sun, towers, palm, birds and wave). */
export function LogoMark({
  className,
  variant = "default",
}: {
  className?: string;
  variant?: "default" | "light";
}) {
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center justify-center overflow-hidden rounded-[24%] bg-white",
        variant === "light" ? "shadow-sm" : "ring-1 ring-black/5",
        className,
      )}
      role="img"
      aria-label="Sunset Group logo"
    >
      <Image
        src={LOGO_SRC}
        alt=""
        width={512}
        height={512}
        priority
        className="h-full w-full object-contain"
      />
    </span>
  );
}

/** Full-size Sunset Group emblem used on the sign-in and password screens. */
export function BrandLogo({ className, priority = false }: { className?: string; priority?: boolean }) {
  return (
    <Image
      src={LOGO_SRC}
      alt="Sunset Group logo"
      width={512}
      height={512}
      priority={priority}
      className={cn("h-auto shrink-0 select-none", className)}
    />
  );
}
