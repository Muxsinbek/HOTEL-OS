"use client";

// Подписка на SSE-поток гостя. Сервер открывает поток снимком статусов, поэтому
// «переподключились» и «узнали правду» — одно и то же действие: после сна вкладки,
// разрыва сети и планового закрытия потока (30 мин) просто подключаемся заново.
import { useEffect, useRef, useState } from "react";

import { guestApi, type RequestStatus } from "@/lib/guest-api";

const EVENTS_URL = "/api/v1/guest/events";
const RECONNECT_MS = [1000, 2000, 5000, 10000];

export type SnapshotItem = {
  request_id: string;
  number: number;
  status: RequestStatus;
  service_code: string;
};

export type StatusEvent = SnapshotItem & { event: string; at: string };

export type EventHandlers = {
  onSnapshot?: (items: SnapshotItem[]) => void;
  onStatus?: (event: StatusEvent) => void;
  /** Сессия кончилась (выселили, QR отозвали, истекла) — страница должна это показать. */
  onSessionEnded?: () => void;
};

export function useGuestEvents(handlers: EventHandlers): { live: boolean } {
  const [live, setLive] = useState(false);
  const latest = useRef(handlers);
  latest.current = handlers;

  useEffect(() => {
    let source: EventSource | null = null;
    let retry = 0;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let stopped = false;

    const close = () => {
      source?.close();
      source = null;
      setLive(false);
    };

    const scheduleReconnect = () => {
      if (stopped || timer) return;
      const delay = RECONNECT_MS[Math.min(retry, RECONNECT_MS.length - 1)];
      retry += 1;
      timer = setTimeout(() => {
        timer = null;
        connect();
      }, delay);
    };

    const checkSession = async () => {
      // EventSource не показывает код ответа: 401 от протухшей сессии выглядит как
      // обрыв сети. Спрашиваем отдельно и только при обрыве.
      try {
        await guestApi.me();
        return true;
      } catch {
        stopped = true;
        close();
        latest.current.onSessionEnded?.();
        return false;
      }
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
          requests: SnapshotItem[];
        };
        latest.current.onSnapshot?.(data.requests);
      });
      const onStatus = (event: Event) => {
        latest.current.onStatus?.(JSON.parse((event as MessageEvent<string>).data) as StatusEvent);
      };
      stream.addEventListener("request.status", onStatus);
      stream.addEventListener("request.created", onStatus);
      stream.addEventListener("closed", (event) => {
        const data = JSON.parse((event as MessageEvent<string>).data) as { reason: string };
        close();
        if (data.reason === "session_ended") {
          stopped = true;
          latest.current.onSessionEnded?.();
          return;
        }
        retry = 0; // плановое закрытие по возрасту потока — подключаемся сразу
        scheduleReconnect();
      });
      stream.addEventListener("error", () => {
        close();
        void checkSession().then((alive) => {
          if (alive) scheduleReconnect();
        });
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
