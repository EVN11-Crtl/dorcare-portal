"""Command-line tools: flask --app app <command>."""
import os

import click
from flask import g

import ai_reader
import benchmark
import maintenance
import database


def register(app, h):
    data_dir, store, new_account = h.data_dir, h.store, h.new_account
    @app.cli.command("set-ai-key")
    @click.option("--key", prompt="Paste the API key (it stays hidden)", hide_input=True)
    @click.option("--url", default=ai_reader.GROQ_URL, show_default=True)
    @click.option("--model", default=ai_reader.GROQ_MODEL, show_default=True)
    def set_ai_key(key, url, model):
        ai_reader.save_env(os.path.join(data_dir, "ai.env"),
                           {"AI_API_KEY": key, "AI_API_URL": url, "AI_MODEL": model})
        click.echo(ai_reader.status(fresh=True)["message"])

    @app.cli.command("set-backup-key")
    @click.option("--key", prompt="Paste the Cohere API key (it stays hidden)", hide_input=True)
    @click.option("--model", default=ai_reader.COHERE_MODEL, show_default=True)
    def set_backup_key(key, model):
        """Cohere becomes the backup, used when the main service fails."""
        ai_reader.save_env(os.path.join(data_dir, "ai.env"), {"COHERE_API_KEY": key, "COHERE_MODEL": model})
        click.echo(ai_reader.status(fresh=True)["message"])

    @app.cli.command("backup")
    @click.option("--to", "folder", default=None, help="Folder for the backup file (default: backups next to the data).")
    def backup(folder):
        """Saves one dated zip with the database and every uploaded file. The portal also does this by itself every day."""
        cloud = bool(database.saved_url(data_dir) or os.environ.get("DATABASE_URL"))
        if cloud:
            click.echo("The cloud database is backed up from the Supabase dashboard (Database > Backups). Saving the uploaded files only.")
        name = maintenance.make_backup(data_dir, cloud, folder)
        click.echo(f"Saved {name}. Keep a copy somewhere other than this computer. It holds health records, so protect it.")

    @app.cli.command("clean-uploads")
    @click.option("--dry-run", is_flag=True, help="Only count what would be removed.")
    def clean_uploads(dry_run):
        """Removes uploaded files that no record uses and that are more than a week old."""
        count, size = maintenance.clean_uploads(data_dir, store.connect, dry_run)
        click.echo(f"{'Would remove' if dry_run else 'Removed'} {count} file(s), {maintenance.size_text(size)}.")

    @app.cli.command("benchmark")
    @click.argument("folder", type=click.Path(exists=True, file_okay=False))
    @click.option("--out", default="ai-benchmark.csv", show_default=True, help="Where to save the results (CSV).")
    @click.option("--pause", default=2.0, show_default=True, help="Seconds to wait between photos (AI services limit requests).")
    def run_benchmark(folder, out, pause):
        """Reads every photo in FOLDER with the AI and compares it with the text file of the same name."""
        if not benchmark.pairs(folder):
            raise click.ClickException("Put photos (rx01.png) and the doctor's text (rx01.txt) in the folder first.")
        ai_reader.ready()
        rows = benchmark.evaluate(folder, ai_reader.read_prescription, pause,
                                  lambda r: click.echo(f"{r['file']}: " + (r["error"] or f"CER {r['cer']:.0%}, WER {r['wer']:.0%}")))
        benchmark.write_csv(rows, out)
        done = [r for r in rows if r["cer"] is not None]
        result = benchmark.summarize([r["cer"] for r in done], [r["wer"] for r in done], len(rows) - len(done))
        click.echo(f"\n{result['n']} read, {result['failed']} failed. Saved {out}.")
        if result["n"]:
            click.echo(f"Mean CER {result['cer']:.1%}, median {result['cer_median']:.1%}, mean WER {result['wer']:.1%}.")
        click.echo(result["verdict"])

    @app.cli.command("create-admin")
    @click.option("--email", prompt=True)
    @click.option("--name", prompt=True)
    @click.password_option()
    def create_admin(email, name, password):
        g.user = None
        try:
            new_account({"email": email, "name": name, "id_number": "ADMIN", "password": password}, "admin")
        except ValueError as e:
            raise click.ClickException(str(e))
        click.echo("Administrator created.")
