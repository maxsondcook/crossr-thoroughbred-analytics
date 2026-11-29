"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { loadUser, signOutAccount } from "../lib/auth";
import { useSalesChrome } from "../lib/SalesChrome";

const LINKS = [
  { href: "/hypomating", label: "HYPOMATING" },
  { href: "/sales", label: "SALES" },
];

export default function Nav() {
  const path = usePathname();
  const { command } = useSalesChrome();
  const [user, setUser] = useState(null);

  useEffect(() => {
    const sync = () => setUser(loadUser());
    sync();
    window.addEventListener("crossr-auth", sync);
    return () => window.removeEventListener("crossr-auth", sync);
  }, []);

  return (
    <header className="topbar">
      {command ? (
        <div className="command-bar">
          <button className="ghost command-back" type="button" onClick={command.onBack}>
            ←
          </button>
          <div className="command-title">{command.title}</div>
        </div>
      ) : (
        <div className="brand-wrap">
          <Link href="/" className="home-btn" aria-label="Home">
            <img src="/crossr-stallion-mark-orange.png" alt="Crossr home" />
          </Link>
          <Link href="/" className="brand-name">CROSSR</Link>
        </div>
      )}
      <nav className="nav">
        {LINKS.map((l) => (
          <Link key={l.href} href={l.href} className={path.startsWith(l.href) ? "active" : ""}>
            {l.label}
          </Link>
        ))}
      </nav>
      {user ? (
        <div className="nav-account">
          {user.is_owner ? <Link href="/admin/access">ACCESS</Link> : null}
          <span className="nav-username">{user.username}</span>
          <button className="ghost" onClick={() => signOutAccount()}>Sign out</button>
        </div>
      ) : (
        <Link className="ghost" href="/signin">Sign in</Link>
      )}
    </header>
  );
}
