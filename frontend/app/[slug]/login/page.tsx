import LoginForm from "./LoginForm";

export default async function LoginPage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  return (
    <main className="mx-auto flex min-h-screen max-w-sm flex-col justify-center gap-6 px-6 py-16">
      <div>
        <p className="text-xs font-medium uppercase tracking-widest text-neutral-500">{slug}</p>
        <h1 className="mt-1 text-2xl font-semibold tracking-tight">Вход для персонала</h1>
      </div>
      <LoginForm slug={slug} />
    </main>
  );
}
