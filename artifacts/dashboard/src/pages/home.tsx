import React, { useEffect, useRef, useState } from "react";
import { format, formatDistanceToNow } from "date-fns";
import {
  useGetDashboardStatus,
  getGetDashboardStatusQueryKey,
  useGetDashboardControls,
  useUpdateDashboardControls,
  useAnalyzeNextCandle,
  useResetDashboardControls,
  UserControlsInputTimeframe,
  AnalyzeResultStatus,
} from "@workspace/api-client-react";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Slider } from "@/components/ui/slider";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Skeleton } from "@/components/ui/skeleton";
import { useDebounce } from "@/hooks/use-debounce";
import {
  Activity, RefreshCw, RotateCcw, TrendingDown, TrendingUp, AlertTriangle,
  Clock, Wifi, WifiOff, Target, BarChart2, Radio, ServerCrash, Cpu, Globe,
  CheckCircle2,
  Settings2
} from "lucide-react";
import { toast } from "sonner";

const PAIRS = [
  { label: "EUR/USD", value: "EUR/USD" },
  { label: "GBP/USD", value: "GBP/USD" },
  { label: "USD/JPY", value: "USD/JPY" },
  { label: "AUD/USD", value: "AUD/USD" },
  { label: "USD/CAD", value: "USD/CAD" },
  { label: "EUR/JPY", value: "EUR/JPY" },
  { label: "GBP/JPY", value: "GBP/JPY" },
  { label: "EUR/GBP", value: "EUR/GBP" },
  { label: "USD/CHF", value: "USD/CHF" },
  { label: "NZD/USD", value: "NZD/USD" },
  { label: "BTC/USD", value: "BTC/USD" },
  { label: "ETH/USD", value: "ETH/USD" },
  { label: "Gold", value: "XAU/USD" },
  { label: "Silver", value: "XAG/USD" },
];

const TIMEFRAMES = [
  { label: "1 Minute", value: "1min" },
  { label: "3 Minutes", value: "3min" },
  { label: "5 Minutes", value: "5min" },
  { label: "15 Minutes", value: "15min" },
];

function StatusDot({ active }: { active: boolean }) {
  return (
    <div className="relative flex items-center justify-center w-3 h-3">
      {active && <span className="absolute inline-flex h-full w-full rounded-full bg-buy opacity-75 animate-ping" />}
      <span className={`relative inline-flex rounded-full h-2 w-2 ${active ? 'bg-buy' : 'bg-destructive'}`} />
    </div>
  );
}

export default function Home() {
  const { data: status, refetch: refetchStatus, isFetching: isStatusFetching } = useGetDashboardStatus({
    query: { queryKey: getGetDashboardStatusQueryKey(), refetchInterval: 5000 }
  });

  return (
    <div className="min-h-[100dvh] bg-background text-foreground flex flex-col font-sans overflow-x-hidden">
      {/* Header */}
      <header className="sticky top-0 z-10 border-b border-border bg-card/80 backdrop-blur-md px-4 py-3 flex flex-col sm:flex-row items-center justify-between gap-4">
        <div className="flex items-center gap-3 w-full sm:w-auto">
          <div className="bg-primary/10 p-2 rounded-md">
            <Radio className="w-5 h-5 text-primary" />
          </div>
          <div>
            <h1 className="font-mono text-lg text-primary uppercase tracking-wider font-bold leading-tight">Signal Bot</h1>
            <div className="text-xs text-muted-foreground font-mono flex items-center gap-2">
              <span className="flex items-center gap-1">
                <StatusDot active={status?.botOnline ?? false} />
                {status?.botOnline ? 'ONLINE' : 'OFFLINE'}
              </span>
              {status?.lastHeartbeatAt && (
                <span className="hidden sm:inline">
                  • Ping: {formatDistanceToNow(new Date(status.lastHeartbeatAt), { addSuffix: true })}
                </span>
              )}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-4 sm:gap-6 text-xs font-mono bg-background/50 p-2 sm:px-4 rounded-md border border-border w-full sm:w-auto justify-center sm:justify-end overflow-x-auto">
          <div className="flex items-center gap-2 whitespace-nowrap">
            <Cpu className="w-4 h-4 text-muted-foreground" />
            <span className="text-muted-foreground hidden md:inline">Core</span>
            <StatusDot active={status?.botOnline ?? false} />
          </div>
          <div className="flex items-center gap-2 whitespace-nowrap">
            <Globe className="w-4 h-4 text-muted-foreground" />
            <span className="text-muted-foreground hidden md:inline">Data</span>
            <StatusDot active={status?.twelvedata?.connected ?? false} />
          </div>
          <div className="flex items-center gap-2 whitespace-nowrap">
            <Wifi className="w-4 h-4 text-muted-foreground" />
            <span className="text-muted-foreground hidden md:inline">Tg</span>
            <StatusDot active={status?.telegram?.connected ?? false} />
          </div>
          <Button
            variant="ghost"
            size="icon"
            className="h-6 w-6 ml-2"
            onClick={() => refetchStatus()}
            disabled={isStatusFetching}
            title="Refresh Status"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isStatusFetching ? 'animate-spin' : ''}`} />
          </Button>
        </div>
      </header>

      <main className="flex-1 p-4 md:p-6 lg:p-8 max-w-[1600px] mx-auto w-full grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Left Column: Controls & Analyze */}
        <div className="lg:col-span-4 flex flex-col space-y-6">
          <ControlsPanel />
          <AnalyzePanel />
        </div>

        {/* Middle/Right Column: Live Data */}
        <div className="lg:col-span-8 flex flex-col space-y-6 min-w-0">
          <StatsGrid stats={status?.stats} />
          <LivePairsPanel pairs={status?.pairs} />
          <HistoryPanel history={status?.history} />
        </div>
      </main>
    </div>
  );
}

function ControlsPanel() {
  const { data: controlsData, isLoading: isControlsLoading } = useGetDashboardControls();
  // Destructure only the stable `mutate` function from the mutation hook.
  // The full mutation object (isPending, isSuccess, etc.) changes identity on
  // every state change, which — when placed in a useEffect deps array — causes
  // an infinite cascade: mutate() → mutation state changes → effect re-fires →
  // lastSaved not yet updated → mutate() again → ... The `mutate` function
  // itself is guaranteed stable by TanStack Query across renders.
  const { mutate: mutateControls } = useUpdateDashboardControls();
  const resetControls = useResetDashboardControls();

  const [pair, setPair] = useState<string>("");
  const [timeframe, setTimeframe] = useState<UserControlsInputTimeframe>("1min");
  const [confidence, setConfidence] = useState<number>(85);

  const initialized = useRef(false);
  // lastSaved tracks what has been (or is being) sent to the server.
  // initialise confidenceMin to 85 (matches the useState default) so the
  // debounce-settling window after initialisation doesn't produce a spurious
  // mismatch before debouncedConfidence has caught up.
  const lastSaved = useRef({ pair: "", timeframe: "1min" as UserControlsInputTimeframe, confidenceMin: 85 });

  useEffect(() => {
    if (controlsData && !initialized.current) {
      setPair(controlsData.pair);
      setTimeframe(controlsData.timeframe as UserControlsInputTimeframe);
      setConfidence(controlsData.confidenceMin);
      // Keep lastSaved.current.confidenceMin in sync with the current
      // *debounced* value (85 = useState initial = debouncedConfidence at this
      // point) so the auto-save effect doesn't fire a spurious PUT during the
      // 400 ms before debouncedConfidence catches up to controlsData value.
      lastSaved.current = {
        pair: controlsData.pair,
        timeframe: controlsData.timeframe as UserControlsInputTimeframe,
        confidenceMin: 85, // matches debouncedConfidence at mount time
      };
      initialized.current = true;
    }
  }, [controlsData]);

  const debouncedConfidence = useDebounce(confidence, 400);

  useEffect(() => {
    if (!initialized.current || !pair || !timeframe) return;

    const current = { pair, timeframe, confidenceMin: debouncedConfidence };
    if (
      lastSaved.current.pair !== current.pair ||
      lastSaved.current.timeframe !== current.timeframe ||
      lastSaved.current.confidenceMin !== current.confidenceMin
    ) {
      // Update lastSaved BEFORE calling mutate so that if the mutation object
      // causes this effect to re-run (e.g. isPending state change), the
      // comparison shows no change and no additional PUT is triggered.
      lastSaved.current = current;
      mutateControls({ data: current }, {
        onError: () => {
          toast.error("Failed to save controls");
        },
      });
    }
  // mutateControls is a stable function reference (guaranteed by TanStack Query)
  // so it won't cause spurious re-runs. The full mutation object is intentionally
  // excluded from deps to prevent the infinite-cascade bug described above.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pair, timeframe, debouncedConfidence]);

  const handleReset = () => {
    resetControls.mutate(undefined, {
      onSuccess: (data) => {
        setPair(data.pair);
        setTimeframe(data.timeframe as UserControlsInputTimeframe);
        setConfidence(data.confidenceMin);
        lastSaved.current = {
          pair: data.pair,
          timeframe: data.timeframe as UserControlsInputTimeframe,
          confidenceMin: data.confidenceMin,
        };
        toast.success("Controls reset to defaults");
      },
      onError: () => {
        toast.error("Failed to reset controls");
      }
    });
  };

  if (isControlsLoading) {
    return <Skeleton className="h-[340px] w-full" />;
  }

  return (
    <Card className="flex flex-col relative overflow-hidden group">
      <div className="absolute top-0 left-0 w-full h-1 bg-gradient-to-r from-primary/50 to-transparent" />
      <CardHeader className="pb-4">
        <div className="flex justify-between items-center">
          <div>
            <CardTitle className="flex items-center gap-2 text-lg">
              <Settings2 className="w-5 h-5 text-primary" /> Target Vector
            </CardTitle>
            <CardDescription className="font-mono mt-1 text-xs">Configure real-time analysis bounds</CardDescription>
          </div>
          <Button variant="outline" size="sm" onClick={handleReset} disabled={resetControls.isPending} className="h-8 text-xs font-mono">
            <RotateCcw className={`w-3.5 h-3.5 mr-2 ${resetControls.isPending ? 'animate-spin' : ''}`} /> Reset
          </Button>
        </div>
      </CardHeader>
      <CardContent className="space-y-6">
        <div className="space-y-2">
          <label className="text-xs font-mono text-muted-foreground uppercase tracking-wider">Asset Pair</label>
          <Select value={pair} onValueChange={setPair}>
            <SelectTrigger className="font-mono h-11 bg-background/50">
              <SelectValue placeholder="Select pair" />
            </SelectTrigger>
            <SelectContent>
              {PAIRS.map(p => (
                <SelectItem key={p.value} value={p.value} className="font-mono">{p.label}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <div className="space-y-2">
          <label className="text-xs font-mono text-muted-foreground uppercase tracking-wider">Timeframe</label>
          <Select value={timeframe} onValueChange={(val) => setTimeframe(val as UserControlsInputTimeframe)}>
            <SelectTrigger className="font-mono h-11 bg-background/50">
              <SelectValue placeholder="Select timeframe" />
            </SelectTrigger>
            <SelectContent>
              {TIMEFRAMES.map(t => (
                <SelectItem key={t.value} value={t.value} className="font-mono">{t.label}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <div className="space-y-4 pt-2">
          <div className="flex justify-between items-center">
            <label className="text-xs font-mono text-muted-foreground uppercase tracking-wider">Confidence Threshold</label>
            <span className="font-mono text-sm bg-primary/10 text-primary px-2 py-0.5 rounded">{confidence}%</span>
          </div>
          <Slider
            min={50}
            max={100}
            step={1}
            value={[confidence]}
            onValueChange={(vals) => setConfidence(vals[0])}
            className="my-4"
          />
        </div>
      </CardContent>
    </Card>
  );
}

function AnalyzePanel() {
  const analyze = useAnalyzeNextCandle();
  const [lastResult, setLastResult] = useState<any>(null);

  const handleAnalyze = () => {
    analyze.mutate(undefined, {
      onSuccess: (res) => {
        setLastResult(res);
        if (res.status === AnalyzeResultStatus.ok) {
          toast.success("Analysis complete");
        } else if (res.status === AnalyzeResultStatus.timeout) {
          toast.warning("Bot timed out while analyzing");
        } else {
          toast.error("Error computing signal");
        }
      },
      onError: () => {
        toast.error("Failed to connect to the bot process");
      }
    });
  };

  return (
    <Card className="flex flex-col bg-card/50 border-primary/20 shadow-[0_0_15px_rgba(0,180,255,0.05)] relative">
      <CardHeader className="pb-3 border-b border-border/50 bg-background/30">
        <CardTitle className="text-base font-mono flex items-center gap-2">
          <Target className="w-4 h-4 text-primary" /> Tactical Read
        </CardTitle>
      </CardHeader>
      <CardContent className="pt-6 min-h-[200px] flex flex-col justify-center">
        {!lastResult && !analyze.isPending && (
          <div className="text-center text-muted-foreground space-y-3 py-6">
            <Activity className="w-10 h-10 mx-auto opacity-20" />
            <p className="text-sm">Awaiting manual intervention.</p>
          </div>
        )}

        {analyze.isPending && (
          <div className="flex flex-col items-center justify-center space-y-4 py-8">
            <div className="relative">
              <div className="w-12 h-12 border-4 border-primary/30 border-t-primary rounded-full animate-spin"></div>
              <Activity className="w-5 h-5 text-primary absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2" />
            </div>
            <p className="text-sm font-mono text-primary animate-pulse">Running algorithms...</p>
          </div>
        )}

        {lastResult && !analyze.isPending && (
          <div className="space-y-5 animate-in fade-in slide-in-from-bottom-2">
            {lastResult.status === AnalyzeResultStatus.timeout && (
              <div className="bg-accent/10 border border-accent/20 rounded-md p-4 text-accent flex items-start gap-3">
                <Clock className="w-5 h-5 shrink-0 mt-0.5" />
                <div className="text-sm space-y-1">
                  <p className="font-bold">Timeout</p>
                  <p className="opacity-90">The bot process did not respond in time. It might be starting up or currently offline.</p>
                </div>
              </div>
            )}
            
            {lastResult.status === AnalyzeResultStatus.error && (
              <div className="bg-destructive/10 border border-destructive/20 rounded-md p-4 text-destructive flex items-start gap-3">
                <ServerCrash className="w-5 h-5 shrink-0 mt-0.5" />
                <div className="text-sm space-y-1">
                  <p className="font-bold">Execution Error</p>
                  <p className="opacity-90">{lastResult.message || "An unexpected error occurred during analysis."}</p>
                </div>
              </div>
            )}

            {lastResult.status === AnalyzeResultStatus.ok && (
              <div className="space-y-4">
                <div className="flex items-center justify-between">
                  <Badge variant="outline" className="font-mono text-xs">{lastResult.symbol} • {lastResult.timeframe}</Badge>
                  <span className="text-xs text-muted-foreground font-mono">
                    {lastResult.timestamp ? format(new Date(lastResult.timestamp), "HH:mm:ss") : "--"}
                  </span>
                </div>

                <div className="flex items-center justify-between border-b border-border/50 pb-4">
                  <div className="space-y-1">
                    <p className="text-xs text-muted-foreground font-mono uppercase">Signal</p>
                    {lastResult.signal === "BUY" && <div className="flex items-center text-buy font-bold text-xl"><TrendingUp className="w-5 h-5 mr-2"/> BUY</div>}
                    {lastResult.signal === "SELL" && <div className="flex items-center text-sell font-bold text-xl"><TrendingDown className="w-5 h-5 mr-2"/> SELL</div>}
                    {(!lastResult.signal || lastResult.signal === "NONE") && <div className="flex items-center text-muted-foreground font-bold text-lg"><Activity className="w-5 h-5 mr-2"/> NONE</div>}
                  </div>
                  {lastResult.confidence != null && (
                    <div className="text-right space-y-1">
                      <p className="text-xs text-muted-foreground font-mono uppercase">Confidence</p>
                      <p className="font-mono text-xl font-bold">{Number(lastResult.confidence).toFixed(1)}%</p>
                    </div>
                  )}
                </div>

                {lastResult.price != null && (
                  <div className="flex justify-between items-center bg-background/50 p-3 rounded-md border border-border">
                    <span className="text-xs text-muted-foreground font-mono">CURRENT PRICE</span>
                    <span className="font-mono font-bold text-primary">{lastResult.price.toFixed(5)}</span>
                  </div>
                )}

                {lastResult.reasons && lastResult.reasons.length > 0 && (
                  <div className="space-y-2 pt-2">
                    <p className="text-xs text-muted-foreground font-mono uppercase">Confluence Vector</p>
                    <ul className="text-xs font-mono space-y-2 bg-background/30 p-3 rounded-md border border-border/50">
                      {lastResult.reasons.map((r: string, i: number) => (
                        <li key={i} className="flex items-start text-muted-foreground">
                          <CheckCircle2 className="w-3.5 h-3.5 text-primary mr-2 shrink-0 mt-0.5" />
                          <span className="leading-snug">{r}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </CardContent>
      <CardFooter className="pt-0 border-t border-border/50 bg-background/30 p-4 mt-auto">
        <Button 
          className="w-full font-mono text-sm h-12 shadow-[0_0_10px_rgba(0,180,255,0.2)] hover:shadow-[0_0_20px_rgba(0,180,255,0.4)] transition-shadow" 
          onClick={handleAnalyze} 
          disabled={analyze.isPending}
        >
          <Activity className={`w-4 h-4 mr-2 ${analyze.isPending ? 'animate-pulse' : ''}`} /> 
          {analyze.isPending ? 'COMPUTING...' : 'ANALYZE NEXT CANDLE'}
        </Button>
      </CardFooter>
    </Card>
  );
}

function StatsGrid({ stats }: { stats?: any }) {
  if (!stats) return <Skeleton className="h-[100px] w-full" />;

  const items = [
    { label: "Today's Signals", value: stats.todaySignals, color: "text-foreground" },
    { label: "Win Rate", value: `${stats.winRate}%`, color: stats.winRate >= 50 ? "text-buy" : "text-sell" },
    { label: "Wins", value: stats.todayWins, color: "text-buy" },
    { label: "Losses", value: stats.todayLosses, color: "text-sell" },
  ];

  return (
    <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
      {items.map((item, i) => (
        <Card key={i} className="bg-background/50 border-border/60">
          <CardContent className="p-4 flex flex-col justify-center h-full">
            <p className="text-xs font-mono text-muted-foreground uppercase tracking-wider mb-1">{item.label}</p>
            <p className={`text-2xl font-mono font-bold ${item.color}`}>{item.value}</p>
          </CardContent>
        </Card>
      ))}
    </div>
  );
}

function LivePairsPanel({ pairs }: { pairs?: any[] }) {
  if (!pairs) return <Skeleton className="h-[300px] w-full" />;

  return (
    <Card className="flex-1 flex flex-col min-h-0 overflow-hidden">
      <CardHeader className="py-4 border-b border-border bg-card/50">
        <CardTitle className="text-base font-mono flex items-center gap-2">
          <BarChart2 className="w-4 h-4 text-primary" /> Active Monitors
        </CardTitle>
      </CardHeader>
      <div className="overflow-auto max-h-[400px]">
        <Table>
          <TableHeader className="bg-background/80 sticky top-0 backdrop-blur-sm shadow-sm">
            <TableRow className="border-border/50 hover:bg-transparent">
              <TableHead className="font-mono text-xs w-[120px]">Asset</TableHead>
              <TableHead className="font-mono text-xs w-[100px]">Price</TableHead>
              <TableHead className="font-mono text-xs text-center w-[100px]">Signal</TableHead>
              <TableHead className="font-mono text-xs text-center w-[80px]">Conf</TableHead>
              <TableHead className="font-mono text-xs hidden md:table-cell">Confluence</TableHead>
              <TableHead className="font-mono text-xs text-right w-[100px] hidden sm:table-cell">Updated</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {pairs.length === 0 && (
              <TableRow>
                <TableCell colSpan={6} className="h-24 text-center text-muted-foreground font-mono text-sm">
                  No monitors active.
                </TableCell>
              </TableRow>
            )}
            {pairs.map((p, i) => (
              <TableRow key={`${p.symbol}-${p.timeframe}-${i}`} className="border-border/30 hover:bg-muted/20">
                <TableCell className="font-mono text-sm font-medium">
                  {p.symbol} <span className="text-muted-foreground text-xs">{p.timeframe}</span>
                </TableCell>
                <TableCell className="font-mono text-sm">{p.price?.toFixed(5) || "--"}</TableCell>
                <TableCell className="text-center">
                  {p.signal === "BUY" && <Badge className="bg-buy/10 text-buy border-buy/20 px-2 py-0">BUY</Badge>}
                  {p.signal === "SELL" && <Badge className="bg-sell/10 text-sell border-sell/20 px-2 py-0">SELL</Badge>}
                  {(!p.signal || p.signal === "NONE") && <span className="text-muted-foreground text-xs font-mono">--</span>}
                </TableCell>
                <TableCell className="text-center font-mono text-sm">
                  {(p.signal === "BUY" || p.signal === "SELL") ? `${Number(p.confidence).toFixed(1)}%` : "--"}
                </TableCell>
                <TableCell className="hidden md:table-cell text-xs text-muted-foreground max-w-[200px] truncate">
                  {p.reasons?.length ? p.reasons.join(", ") : "--"}
                </TableCell>
                <TableCell className="text-right font-mono text-xs text-muted-foreground hidden sm:table-cell">
                  {p.updatedAt ? formatDistanceToNow(new Date(p.updatedAt), { addSuffix: true }) : "--"}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </Card>
  );
}

function HistoryPanel({ history }: { history?: any[] }) {
  if (!history) return <Skeleton className="h-[200px] w-full" />;

  return (
    <Card className="flex flex-col overflow-hidden">
      <CardHeader className="py-4 border-b border-border bg-card/50 flex flex-row items-center justify-between">
        <CardTitle className="text-base font-mono flex items-center gap-2">
          <Clock className="w-4 h-4 text-primary" /> Broadcast History
        </CardTitle>
        <Badge variant="outline" className="font-mono text-xs">{history.length} Records</Badge>
      </CardHeader>
      <div className="overflow-auto max-h-[300px]">
        <Table>
          <TableBody>
            {history.length === 0 && (
              <TableRow>
                <TableCell className="h-24 text-center text-muted-foreground font-mono text-sm">
                  No signals broadcasted yet.
                </TableCell>
              </TableRow>
            )}
            {history.map((h) => (
              <TableRow key={h.id} className="border-border/30 hover:bg-muted/20">
                <TableCell className="w-[100px] text-xs text-muted-foreground font-mono hidden sm:table-cell">
                  {format(new Date(h.timestamp), "HH:mm:ss")}
                </TableCell>
                <TableCell className="font-mono text-sm">
                  {h.symbol} <span className="text-muted-foreground text-xs ml-1">{h.timeframe}</span>
                </TableCell>
                <TableCell>
                  <span className={`font-mono text-sm font-bold flex items-center ${h.direction === 'BUY' ? 'text-buy' : 'text-sell'}`}>
                    {h.direction === 'BUY' ? <TrendingUp className="w-3.5 h-3.5 mr-1" /> : <TrendingDown className="w-3.5 h-3.5 mr-1" />}
                    {h.direction}
                  </span>
                </TableCell>
                <TableCell className="font-mono text-sm">{Number(h.confidence).toFixed(1)}%</TableCell>
                <TableCell className="text-xs text-muted-foreground truncate max-w-[150px] md:max-w-[300px]">
                  {h.reasons?.join(" • ")}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </Card>
  );
}