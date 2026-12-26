"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { BarChart3, LogOut, Menu, Ticket, User as UserIcon, X } from "lucide-react";
import { useState } from "react";
import { useAuth } from "./AuthProvider";

export function Navbar() {
  const { user, logout } = useAuth();
  const pathname = usePathname();
  const router = useRouter();
  const [menuOpen, setMenuOpen] = useState(false);

  const navLink = (href: string, label: string, icon?: React.ReactNode) => {
    const active = pathname === href || (href !== "/" && pathname.startsWith(href));
    return (
      <Link
        href={href}
        onClick={() => setMenuOpen(false)}
        className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-sm font-medium transition ${
          active
            ? "bg-blue-700 text-white"
            : "text-slate-700 hover:bg-slate-100 hover:text-slate-900"
        }`}
      >
        {icon}
        {label}
      </Link>
    );
  };

  async function handleLogout() {
    await logout();
    setMenuOpen(false);
    router.push("/");
  }

  return (
    <header className="sticky top-0 z-40 border-b border-slate-200 bg-white/95 backdrop-blur">
      <div className="mx-auto flex h-16 max-w-7xl items-center justify-between px-4 sm:px-6">
        <Link
          href="/"
          className="flex items-center gap-2 font-bold tracking-tight text-slate-900"
          aria-label="DhakaLive Home"
        >
          <span className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-blue-700 text-white">
            <Ticket className="h-5 w-5" aria-hidden="true" />
          </span>
          <span className="text-base sm:text-lg">DhakaLive</span>
        </Link>

        <nav className="hidden items-center gap-1 md:flex" aria-label="Main navigation">
          {navLink("/", "Seat Map")}
          {user && navLink("/bookings", "My Bookings")}
          {user?.role === "organizer" &&
            navLink("/organizer", "Organizer", <BarChart3 className="h-4 w-4" aria-hidden="true" />)}
        </nav>

        <div className="hidden items-center gap-3 md:flex">
          {user ? (
            <>
              <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-xs font-medium text-slate-700">
                <UserIcon className="h-3.5 w-3.5" aria-hidden="true" />
                <span className="max-w-[160px] truncate">{user.email}</span>
                <span className="rounded bg-blue-100 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-blue-800">
                  {user.role}
                </span>
              </span>
              <button
                type="button"
                onClick={handleLogout}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                <LogOut className="h-4 w-4" aria-hidden="true" />
                Sign out
              </button>
            </>
          ) : (
            <Link
              href="/login"
              className="inline-flex items-center rounded-lg bg-blue-700 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-800"
            >
              Sign in
            </Link>
          )}
        </div>

        <button
          type="button"
          onClick={() => setMenuOpen((v) => !v)}
          className="inline-flex h-10 w-10 items-center justify-center rounded-lg border border-slate-200 text-slate-700 md:hidden"
          aria-expanded={menuOpen}
          aria-label="Toggle navigation menu"
        >
          {menuOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
        </button>
      </div>

      {menuOpen && (
        <div className="border-t border-slate-200 bg-white px-4 py-3 md:hidden">
          <div className="flex flex-col gap-2">
            {navLink("/", "Seat Map")}
            {user && navLink("/bookings", "My Bookings")}
            {user?.role === "organizer" &&
              navLink("/organizer", "Organizer Dashboard", <BarChart3 className="h-4 w-4" aria-hidden="true" />)}
            {user ? (
              <div className="mt-2 flex items-center justify-between border-t border-slate-100 pt-3">
                <div className="min-w-0">
                  <p className="truncate text-xs font-medium text-slate-800">{user.email}</p>
                  <p className="text-[11px] uppercase text-slate-500">{user.role}</p>
                </div>
                <button
                  type="button"
                  onClick={handleLogout}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-700"
                >
                  <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
                  Sign out
                </button>
              </div>
            ) : (
              <Link
                href="/login"
                onClick={() => setMenuOpen(false)}
                className="mt-1 rounded-lg bg-blue-700 px-4 py-2 text-center text-sm font-semibold text-white"
              >
                Sign in / Register
              </Link>
            )}
          </div>
        </div>
      )}
    </header>
  );
}
