"use client";

// Живая лента дашборда. Поток тот же, что у гостя, только снимок другой: открытые
// заявки отеля целиком, дальше события своего отеля.
import { useEffect, useRef, useState } from "react";

import type { RequestStatus, StaffRequest } from "@/lib/requests-api";

const EVENTS_URL = "/api/v1/staff/events";
const RECONNECT_MS = [1000, 2000, 5000, 10000];

export type StaffEvent = {
  event: "request.created" | "request.status";
  request_id: string;
  room_id: string;
  number: number;
  status: RequestStatus;
  service_code: string;
  at: string;
};

export type Handlers = {
  onSnapshot: (requests: StaffRequest[]) => void;
  onEvent: (event: StaffEvent) => void;
  onSessionEnded?: () => void;
};

export function useStaffEvents(handlers: Handlers): { live: boolean } {
  const [live, setLive] = useState(false);
  const latest = useRef(handlers);
  latest.current = handlers;

  useEffect(() => {
    let source: EventSource | null = null;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let retry = 0;
    let stopped = false;

    const close = () => {
      source?.close();
      source = null;
      setLive(false);
    };

    const reconnect = () => {
      if (stopped || timer) return;
      const delay = RECONNECT_MS[Math.min(retry, RECONNECT_MS.length - 1)];
      retry += 1;
      timer = setTimeout(() => {
        timer = null;
        connect();
      }, delay);
    };

    const connect = () => {
      if (stopped || document.visibilityState === "hidden") return;
      close();
      const stream = new EventSource(EVENTS_URL);
      source = stream;

      stream.addEventListener("open", () => {
        retry = 0;
        setLive(true);
      });
      stream.addEventListener("snapshot", (event) => {
        const data = JSON.parse((event as MessageEvent<string>).data) as {
          requests: StaffRequest[];
        };
        latest.current.onSnapshot(data.requests);
      });
      const onEvent = (event: Event) => {
        latest.current.onEvent(JSON.parse((event as MessageEvent<string>).data) as StaffEvent);
      };
      stream.addEventListener("request.created", onEvent);
      stream.addEventListener("request.status", onEvent);
      stream.addEventListener("closed", () => {
        close();
        retry = 0;                 // плановое закрытие (30 мин) — подключаемся сразу
        reconnect();
      });
      stream.addEventListener("error", () => {
        close();
        reconnect();
      });
    };

    const onVisibility = () => {
      if (document.visibilityState === "hidden") close();
      else {
        retry = 0;
        connect();
      }
    };

    connect();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      stopped = true;
      document.removeEventListener("visibilitychange", onVisibility);
      if (timer) clearTimeout(timer);
      close();
    };
  }, []);

  return { live };
}
