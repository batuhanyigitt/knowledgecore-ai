"use client";
import { Fragment, useEffect, useRef, useState } from "react";
import { ask, type Claim, type Reply } from "./chat";

const publicDemo = process.env.NEXT_PUBLIC_KC_DEMO === "public";
const stores = {
  oakline: {
    name: "Oakline Home",
    questions: [
      "Satın aldığım ürünü kaç gün içinde iade edebilirim?",
      "Polonya’da BLIK ile ödeme yapabilir miyim?",
      "Oakline OD-C45 sandalye garantisi kaç yıl?",
    ],
  },
  bergwerk: {
    name: "Bergwerk Outdoor",
    questions: [
      "Satın aldığım ürünü kaç gün içinde iade edebilirim?",
      "Bergwerk Outdoor hangi ödeme yöntemlerini kabul ediyor?",
      "TrailPeak 2 çadırının garantisi kaç yıl?",
    ],
  },
  lale: {
    name: "Lale Bebek",
    questions: [
      "Bir ürünü kaç gün içinde iade edebilirim?",
      "Lale Bebek’te iade kargo kodu nedir?",
      "Gözcü BM-5 bebek telsizi garantisi ne kadar?",
    ],
  },
};
const roles = {
  customer: "Müşteri",
  support_agent: "Destek ekibi",
  staff: "Personel",
};
const labels = { tr: "Türkçe", en: "English", de: "Deutsch", pl: "Polski" };
const paths = {
  add: "M12 5v14M5 12h14",
  send: "M12 20V4m-7 7 7-7 7 7",
  stop: "M6 6h12v12H6z",
  down: "m7 10 5 5 5-5",
  close: "M6 6l12 12M6 18 18 6",
  store:
    "M4 10v11h16V10M2 9l2-6h16l2 6a3 3 0 0 1-5 2 3 3 0 0 1-5 0 3 3 0 0 1-5 0 3 3 0 0 1-5-2M9 21v-6h6v6",
  user: "M5 21v-2a7 5 0 0 1 14 0v2M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0",
  back: "M3 11a9 9 0 1 1 3 8M3 4v7h7M12 7v5l3 2",
  pay: "M3 5h18v14H3zM3 10h18M7 15h3",
  shield: "m12 2 8 3v6q0 7-8 11-8-4-8-11V5zM8 11l3 3 5-5",
  arrow: "M5 19 18 6M6 6h12v12",
  chat: "M4 4h16v13H9l-5 4z",
  book: "M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1v14",
  globe:
    "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M2 12h20M12 2q-9 10 0 20 9-10 0-20",
  menu: "M3 5h18M3 12h18M3 19h18",
  panel: "M3 4h18v16H3zM9 4v16",
  file: "M5 2h9l5 5v15H5zM14 2v6h5M9 12h6M9 16h6",
};
type IconName = keyof typeof paths;
function Icon({ name }: { name: IconName }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      fill={name === "stop" ? "currentColor" : "none"}
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={paths[name]} />
    </svg>
  );
}
function Mark() {
  return (
    <svg viewBox="0 0 48 48" aria-hidden="true" className="mark">
      <path
        fill="currentColor"
        d="M24 2 46 14 24 26 2 14zM2 23l6-3 16 9 16-9 6 3-22 12zM2 32l6-3 16 9 16-9 6 3-22 12z"
      />
    </svg>
  );
}
type Turn = {
  id: number;
  question: string;
  state: "pending" | "done" | "stopped" | "error";
  claims: Claim[];
  reply?: Reply;
  error?: string;
};
type Source = { key: string; text: string };
function SourcePanel({ source, close }: { source: Source; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  const [doc, location] = source.key.split("#");
  return (
    <dialog
      ref={ref}
      aria-label="Kaynak metni"
      onCancel={close}
      onClick={(e) => {
        if (e.target === ref.current) close();
      }}
    >
      <article>
        <header>
          <Icon name="book" />
          Kaynak metni
          <button autoFocus aria-label="Kapat" onClick={close}>
            <Icon name="close" />
          </button>
        </header>
        <div className="sourceText">
          <small>ORİJİNAL BELGE</small>
          <h2>{doc.replaceAll("-", " ")}</h2>
          <code>
            {location?.replace(/^p(\d+)-c(\d+)$/, "Sayfa $1 · Parça $2")}
          </code>
          <section>
            {source.text
              .split(/(\*\*[^*]+\*\*)/g)
              .map((part, i) =>
                part.startsWith("**") ? (
                  <strong key={i}>{part.slice(2, -2)}</strong>
                ) : (
                  <Fragment key={i}>{part.replace(/^#+ /gm, "")}</Fragment>
                ),
              )}
          </section>
        </div>
      </article>
    </dialog>
  );
}
function Picker({
  name,
  icon,
  value,
  options,
  change,
}: {
  name: string;
  icon: IconName;
  value: string;
  options: Record<string, string>;
  change: (value: string) => void;
}) {
  return (
    <label className="picker">
      <Icon name={icon} />
      <select
        aria-label={name}
        value={value}
        disabled={publicDemo && Object.keys(options).length === 1}
        onChange={(e) => change(e.target.value)}
      >
        {Object.entries(options).map(([v, n]) => (
          <option key={v} value={v}>
            {n}
          </option>
        ))}
      </select>
      {(!publicDemo || Object.keys(options).length > 1) && <Icon name="down" />}
    </label>
  );
}
export default function Page() {
  const [store, setStore] = useState<keyof typeof stores>("oakline");
  const [role, setRole] = useState<keyof typeof roles>("customer");
  const [language, setLanguage] = useState("tr");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState("");
  const [source, setSource] = useState<Source | null>(null);
  const [open, setOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  useEffect(() => {
    const wide = matchMedia("(min-width:801px)");
    const close = () => setOpen(false);
    wide.addEventListener("change", close);
    return () => wide.removeEventListener("change", close);
  }, []);
  const active = useRef<AbortController | null>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const busy = turns.at(-1)?.state === "pending";
  const empty = !turns.length;
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [turns]);
  useEffect(() => () => active.current?.abort(), []);
  function reset() {
    active.current?.abort();
    active.current = null;
    setTurns([]);
    setSource(null);
    setDraft("");
    setOpen(false);
    field.current?.focus();
  }
  function stop() {
    active.current?.abort();
    active.current = null;
    setTurns((all) =>
      all.map((t) =>
        t.state === "pending" ? { ...t, state: "stopped", claims: [] } : t,
      ),
    );
  }
  async function submit(raw: string) {
    const question = raw.trim();
    if (!question || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    const id = Date.now();
    setDraft("");
    setTurns((list) => [
      ...list.slice(-29),
      { id, question, state: "pending", claims: [] },
    ]);
    function update(fn: (turn: Turn) => Turn) {
      if (!controller.signal.aborted)
        setTurns((list) => list.map((t) => (t.id === id ? fn(t) : t)));
    }
    try {
      const reply = await ask(
        { tenant: store, role, language, question },
        controller.signal,
        (claim) => update((t) => ({ ...t, claims: [...t.claims, claim] })),
      );
      update((t) => ({ ...t, state: "done", claims: reply.claims, reply }));
    } catch (error) {
      update((t) => ({
        ...t,
        state: "error",
        claims: [],
        error:
          error instanceof Error && error.message === "expired"
            ? "Demo oturumu sona erdi."
            : "Yanıt alınamadı. Bağlantıyı kontrol edip tekrar deneyin.",
      }));
    } finally {
      if (active.current === controller) active.current = null;
    }
  }
  return (
    <div
      className={
        "shell" + (open ? " open" : "") + (collapsed ? " collapsed" : "")
      }
      onKeyDown={(e) => {
        if (e.key === "Escape") setOpen(false);
      }}
    >
      {open && (
        <button
          className="veil"
          aria-label="Menüyü kapat"
          onClick={() => setOpen(false)}
        />
      )}
      <aside>
        <div className="brand">
          <Mark />
          KnowledgeCore
          <button
            className="mobile"
            aria-label="Menüyü kapat"
            onClick={() => setOpen(false)}
          >
            <Icon name="close" />
          </button>
        </div>
        <button className="new" onClick={reset}>
          <Icon name="add" />
          Yeni sohbet
        </button>
        <div className="config">
          <small>MAĞAZA</small>
          <Picker
            icon="store"
            name="Mağaza"
            options={publicDemo ? { oakline: stores.oakline.name } : Object.fromEntries(
              Object.entries(stores).map(([key, v]) => [key, v.name]),
            )}
            value={store}
            change={(s) => {
              reset();
              setStore(s as keyof typeof stores);
            }}
          />
          <small>ERİŞİM ROLÜ</small>
          <Picker
            icon="user"
            name="Erişim rolü"
            options={publicDemo ? { customer: roles.customer } : roles}
            value={role}
            change={(s) => {
              reset();
              setRole(s as keyof typeof roles);
            }}
          />
        </div>
        <nav aria-label="Bu sohbetteki sorular">
          <small>BU SOHBETTE</small>
          {empty ? (
            <p>Sorduğunuz sorular burada görünecek.</p>
          ) : (
            turns.map((t) => (
              <button
                key={t.id}
                onClick={() => {
                  setOpen(false);
                  document.getElementById("q" + t.id)?.scrollIntoView();
                }}
              >
                <Icon name="chat" />
                <span>{t.question}</span>
              </button>
            ))
          )}
        </nav>
        <div className="local">
          <i />
          {publicDemo ? "Herkese açık demo" : "Yerel demo"} <span>v0.1</span>
        </div>
      </aside>
      <main inert={open}>
        <header>
          <button
            className="desktop"
            aria-label="Yan paneli aç veya kapat"
            onClick={() => setCollapsed((v) => !v)}
          >
            <Icon name="panel" />
          </button>
          <button
            className="mobile"
            aria-label="Menüyü aç"
            onClick={() => {
              setOpen(true);
              requestAnimationFrame(() =>
                document
                  .querySelector<HTMLButtonElement>(".brand button")
                  ?.focus(),
              );
            }}
          >
            <Icon name="menu" />
          </button>
          <span>{stores[store].name}</span>
          <b>/</b>
          <span>{roles[role]}</span>
          <Picker
            name="Yanıt dili"
            icon="globe"
            options={labels}
            value={language}
            change={setLanguage}
          />
        </header>
        <div className={empty ? "workspace empty" : "workspace"}>
          {empty ? (
            <section className="intro">
              <div className="emblem">
                <Mark />
              </div>
              <h1>Ne öğrenmek istersiniz?</h1>
              <p>
                {stores[store].name} belgelerinden kaynaklarıyla birlikte yanıt
                alın.
              </p>
            </section>
          ) : (
            <div className="feed" role="log" aria-label="Sohbet">
              <div className="width">
                {turns.map((t) => {
                  const ids = [
                    ...new Set(t.claims.flatMap((c) => c.chunk_ids)),
                  ];
                  return (
                    <article className="turn" id={"q" + t.id} key={t.id}>
                      <div className="question">{t.question}</div>
                      <div className="assistant">
                        <Mark />
                        <strong>KnowledgeCore</strong>
                      </div>
                      {t.claims.map((c, i) => (
                        <p key={i}>
                          {c.text}{" "}
                          {c.chunk_ids.map((key) => (
                            <button
                              className="cite"
                              key={key}
                              disabled={!t.reply?.sources[key]}
                              aria-label={"Kaynak " + (ids.indexOf(key) + 1)}
                              onClick={() =>
                                setSource({ key, text: t.reply!.sources[key] })
                              }
                            >
                              {ids.indexOf(key) + 1}
                            </button>
                          ))}
                        </p>
                      ))}
                      {t.state === "pending" && (
                        <p className="status">
                          <i />
                          Belgeler inceleniyor…
                        </p>
                      )}
                      {t.state === "stopped" && (
                        <p className="status">Yanıt durduruldu.</p>
                      )}
                      {t.state === "error" && (
                        <div role="alert" className="failure">
                          {t.error}{" "}
                          <button
                            disabled={busy}
                            onClick={() => submit(t.question)}
                          >
                            Tekrar dene
                          </button>
                        </div>
                      )}
                      {t.reply?.status === "insufficient_evidence" && (
                        <div className="missing">
                          <strong>Yeterli kanıt yok</strong>Bu soruyu yanıtlamak
                          için erişebildiğim belgelerde yeterli bilgi bulamadım.
                        </div>
                      )}
                      {t.reply &&
                        ids.map((key, i) => (
                          <button
                            key={key}
                            className="source"
                            onClick={() =>
                              setSource({ key, text: t.reply!.sources[key] })
                            }
                          >
                            <Icon name="file" />
                            {i + 1}. {key.split("#")[0].replaceAll("-", " ")}
                            <Icon name="arrow" />
                          </button>
                        ))}
                    </article>
                  );
                })}
                <div ref={bottom} />
              </div>
            </div>
          )}
          <div className="width controls">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (busy) stop();
                else submit(draft);
              }}
            >
              <textarea
                ref={field}
                rows={2}
                placeholder="Bir soru sorun…"
                aria-label="Sorunuz"
                maxLength={2000}
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (
                    e.key === "Enter" &&
                    !e.shiftKey &&
                    !e.nativeEvent.isComposing
                  ) {
                    e.preventDefault();
                    if (!busy) submit(draft);
                  }
                }}
              />
              <div className="actions">
                <Icon name="book" />
                <span>Mağaza belgeleri</span>
                <button
                  aria-label={busy ? "Yanıtı durdur" : "Gönder"}
                  disabled={!busy && !draft.trim()}
                >
                  <Icon name={busy ? "stop" : "send"} />
                </button>
              </div>
            </form>
            {empty && (
              <section className="suggestions" aria-label="Örnek sorular">
                {stores[store].questions.map((q, i) => (
                  <button key={q} onClick={() => submit(q)}>
                    <span>
                      <Icon
                        name={i === 0 ? "back" : i === 1 ? "pay" : "shield"}
                      />
                      <Icon name="arrow" />
                    </span>
                    {q}
                  </button>
                ))}
              </section>
            )}
          </div>
        </div>
        <footer>Yanıtları doğrulamak için kaynakları inceleyin.</footer>
      </main>
      {source && <SourcePanel source={source} close={() => setSource(null)} />}
    </div>
  );
}
