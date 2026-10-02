import { DatabaseSync, backup } from "node:sqlite";
import { resolve } from "node:path";

const [source, destination] = process.argv.slice(2);
if (!source || !destination || resolve(source) === resolve(destination)) {
  throw new Error("Fournir deux chemins distincts : base source et sauvegarde.");
}
const database = new DatabaseSync(resolve(source), { readOnly: true });
try {
  await backup(database, resolve(destination));
} finally {
  database.close();
}
console.log("Sauvegarde SQLite cohérente créée.");
