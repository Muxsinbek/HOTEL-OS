// Иконки услуг — inline SVG: пять картинок не стоят сетевого запроса и библиотеки.
// Имя приходит из каталога (service_types.icon); незнакомое — нейтральная звёздочка.
const PATHS: Record<string, string> = {
  car: "M5 16.5V18a1 1 0 0 1-1 1H3.5a1 1 0 0 1-1-1v-5.2c0-.4.1-.8.3-1.1l2-3.4A2 2 0 0 1 6.5 7h11a2 2 0 0 1 1.7 1l2 3.4c.2.3.3.7.3 1.1V18a1 1 0 0 1-1 1H20a1 1 0 0 1-1-1v-1.5M5 16.5h14M5 16.5a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3Zm14 0a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3ZM4 12h16",
  plane: "M10.5 3.5 4 12l6.5 8.5 1.5-3.5-3-5 3-5-1.5-3.5ZM12 12h9",
  sparkles:
    "M12 3v4m0 10v4m-4.5-9H3m18 0h-4.5M7.8 7.8 5 5m14 14-2.8-2.8m0-8.4L19 5M5 19l2.8-2.8M12 9.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5Z",
  bell: "M6 9a6 6 0 1 1 12 0c0 4 1.5 5.5 1.5 5.5h-15S6 13 6 9Zm3.5 8.5a2.5 2.5 0 0 0 5 0",
  wrench:
    "M14.5 6.5a3.5 3.5 0 0 1 4.9-3.2L16.8 6l.7 3 3-.7 2.7-2.6a3.5 3.5 0 0 1-4.6 4.4L6.8 21.4a2 2 0 0 1-2.8-2.8L15.4 7.3a3.5 3.5 0 0 1-.9-.8Z",
  default: "M12 4v16m8-8H4",
};

export function ServiceIcon({ name, className }: { name: string | null; className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className ?? "h-7 w-7"}
    >
      <path d={PATHS[name ?? "default"] ?? PATHS.default} />
    </svg>
  );
}
