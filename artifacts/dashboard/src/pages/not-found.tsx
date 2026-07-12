import React from "react";
import { Link } from "wouter";
import { Button } from "@/components/ui/button";

export default function NotFound() {
  return (
    <div className="flex flex-col items-center justify-center min-h-screen bg-background text-foreground p-4">
      <div className="space-y-4 text-center max-w-md">
        <h1 className="text-8xl font-mono font-bold text-primary">404</h1>
        <h2 className="text-2xl font-bold tracking-tight">Page Not Found</h2>
        <p className="text-muted-foreground">
          The quadrant you are looking for does not exist in our charts.
        </p>
        <div className="pt-6">
          <Button asChild>
            <Link href="/">Return to Cockpit</Link>
          </Button>
        </div>
      </div>
    </div>
  );
}