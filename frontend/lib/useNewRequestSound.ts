"use client";

// Звук на новую заявку. Два ограничения, оба из жизни:
//  1. Браузер не даёт играть звук до первого клика по странице — пока не дал,
//     показываем подсказку, а не «молчим и делаем вид, что всё работает».
//  2. Ночной ресепшен звук выключает, и настройка должна пережить перезагрузку —
//     это единственное, что мы храним в localStorage: настройка рабочего места,
//     а не данные заявок.
import { useCallback, useEffect, useRef, useState } from "react";

const STORAGE_KEY = "hotelos.dashboard.sound";

type AudioContextConstructor = typeof AudioContext;

function audioContextClass(): AudioContextConstructor | null {
  if (typeof window === "undefined") return null;
  const legacy = (window as unknown as { webkitAudioContext?: AudioContextConstructor })
    .webkitAudioContext;
  return window.AudioContext ?? legacy ?? null;
}

function readStored(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEY) !== "off";
  } catch {
    return true;     // приватный режим или запрет хранилища — звук по умолчанию включён
  }
}

export function useNewRequestSound() {
  const [enabled, setEnabled] = useState(true);
  const [unlocked, setUnlocked] = useState(false);
  const context = useRef<AudioContext | null>(null);

  useEffect(() => setEnabled(readStored()), []);

  const ensureContext = useCallback(() => {
    const Ctor = audioContextClass();
    if (!Ctor) return null;
    context.current ??= new Ctor();
    return context.current;
  }, []);

  // Разблокировка по первому же клику/нажатию: этого требует политика автоплея.
  useEffect(() => {
    const unlock = () => {
      const ctx = ensureContext();
      if (!ctx) return;
      void ctx.resume().then(() => setUnlocked(ctx.state === "running"));
    };
    document.addEventListener("pointerdown", unlock);
    document.addEventListener("keydown", unlock);
    return () => {
      document.removeEventListener("pointerdown", unlock);
      document.removeEventListener("keydown", unlock);
    };
  }, [ensureContext]);

  const toggle = useCallback(() => {
    setEnabled((current) => {
      const next = !current;
      try {
        localStorage.setItem(STORAGE_KEY, next ? "on" : "off");
      } catch {
        /* настройка не сохранится — не повод ломать дашборд */
      }
      if (next) {
        const ctx = ensureContext();
        void ctx?.resume().then(() => setUnlocked(ctx.state === "running"));
      }
      return next;
    });
  }, [ensureContext]);

  /** Короткий двойной сигнал — заметный в холле, но не пугающий гостя у стойки. */
  const play = useCallback(() => {
    if (!enabled) return;
    const ctx = ensureContext();
    if (!ctx || ctx.state !== "running") return;
    const now = ctx.currentTime;
    for (const [index, frequency] of [880, 1174].entries()) {
      const oscillator = ctx.createOscillator();
      const gain = ctx.createGain();
      oscillator.frequency.value = frequency;
      oscillator.type = "sine";
      gain.gain.setValueAtTime(0.0001, now + index * 0.18);
      gain.gain.exponentialRampToValueAtTime(0.25, now + index * 0.18 + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + index * 0.18 + 0.16);
      oscillator.connect(gain).connect(ctx.destination);
      oscillator.start(now + index * 0.18);
      oscillator.stop(now + index * 0.18 + 0.18);
    }
  }, [enabled, ensureContext]);

  return { enabled, unlocked, toggle, play };
}
