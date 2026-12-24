import type { Config } from "tailwindcss";

/** Theme colours come from RGB channel variables in globals.css so opacity modifiers (e.g. bg-accent/20) work. */
const rgb = (name: string) => `rgb(var(--rgb-${name}) / <alpha-value>)`;

const config: Config = {
  content: ["./src/**/*.{ts,tsx}"],
  darkMode: "class",
  theme: {
    extend: {
      colors: {
        primary: {
          DEFAULT: rgb("primary"),
          hover: rgb("primary-hover"),
        },
        sidebar: rgb("sidebar"),
        accent: {
          DEFAULT: rgb("accent"),
          soft: rgb("accent-soft"),
        },
        background: rgb("background"),
        surface: rgb("surface"),
        ink: rgb("text"),
        muted: rgb("muted"),
        border: rgb("border"),
        success: {
          DEFAULT: rgb("success"),
          soft: rgb("success-soft"),
        },
        warning: {
          DEFAULT: rgb("warning"),
          soft: rgb("warning-soft"),
        },
        danger: {
          DEFAULT: rgb("danger"),
          soft: rgb("danger-soft"),
        },
        info: {
          DEFAULT: rgb("info"),
          soft: rgb("info-soft"),
        },
        neutralsoft: rgb("neutral-soft"),
      },
      fontFamily: {
        sans: [
          "var(--font-inter)",
          "var(--font-bangla)",
          "Inter",
          "Hind Siliguri",
          "ui-sans-serif",
          "system-ui",
          "-apple-system",
          "Segoe UI",
          "sans-serif",
        ],
      },
      fontSize: {
        base: ["15px", { lineHeight: "1.55" }],
        "base-lg": ["16px", { lineHeight: "1.55" }],
        page: ["24px", { lineHeight: "1.25" }],
        "page-sm": ["22px", { lineHeight: "1.3" }],
        card: ["16px", { lineHeight: "1.4" }],
        table: ["14px", { lineHeight: "1.45" }],
      },
      boxShadow: {
        card: "var(--shadow-card)",
        "card-hover": "var(--shadow-card-hover)",
        pop: "var(--shadow-pop)",
      },
      screens: {
        xs: "390px",
      },
    },
  },
  plugins: [],
};

export default config;
