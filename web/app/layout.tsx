import "./style.css";
export const metadata = {
  title: "KnowledgeCore · Knowledge assistant",
  description: "Get answers with citations from store documents.",
};
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
