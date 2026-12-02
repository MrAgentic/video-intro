import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Welcome intro",
  description: "Your personal onboarding video",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
