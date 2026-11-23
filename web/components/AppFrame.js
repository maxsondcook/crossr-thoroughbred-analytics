"use client";

import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import Nav from "./Nav";
import ViewTracker from "./ViewTracker";
import { loadUser, refreshAuth } from "../lib/auth";
import { SalesChromeProvider } from "../lib/SalesChrome";

export default function AppFrame({ children }) {
  const path = usePathname();
  const [user, setUser] = useState(null);

  useEffect(() => {
    refreshAuth().then((data) => setUser(data.user));
    const sync = () => setUser(loadUser());
    window.addEventListener("crossr-auth", sync);
    return () => window.removeEventListener("crossr-auth", sync);
  }, []);

  if (path === "/signin" || path.startsWith("/guest/")) {
    return children;
  }

  const sales = path.startsWith("/sales");
  const demo = user?.role === "demo";

  return (
    <SalesChromeProvider>
      <div className={`shell${sales ? " shell-sales" : ""}`}>
        <ViewTracker />
        <Nav />
        {demo ? (
          <p className="demo-banner">
            Portfolio demonstration. Every horse, fee, race, and sale on this account is synthetic.
            It is not the historical database.
          </p>
        ) : null}
        {children}
      </div>
    </SalesChromeProvider>
  );
}
