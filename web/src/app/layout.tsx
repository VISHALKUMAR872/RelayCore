import type { Metadata } from "next";
import type { ReactNode } from "react";

import "./globals.css";

export const metadata: Metadata = {
  title: "RelayCore | Multi-Agent Voice Operations",
  description:
    "Real-time fintech voice agent handoffs with persistent memory and measurable latency.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
