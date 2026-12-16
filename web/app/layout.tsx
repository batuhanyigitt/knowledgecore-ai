import "./style.css";
export const metadata = {
  title: "KnowledgeCore · Bilgi asistanı",
  description: "Mağaza belgelerinde kaynaklı arama",
};
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="tr">
      <body>{children}</body>
    </html>
  );
}
