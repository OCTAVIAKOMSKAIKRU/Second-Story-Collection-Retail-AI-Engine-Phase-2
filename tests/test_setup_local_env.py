"""scripts/setup_local_env.py: makes a local .env without ever overwriting or printing a secret."""
import shutil

from scripts.setup_local_env import ROOT, main, parse


def test_creates_env_with_a_generated_key_and_keeps_existing_values(tmp_path, capsys):
    shutil.copy(f"{ROOT}/.env.example", tmp_path / ".env.example")
    assert main(str(tmp_path)) == 0
    first = parse(tmp_path / ".env")
    assert first["ACCOUNTS_ENABLED"] == "1" and first["ACCOUNTS_DEMO"] == "1"
    assert len(first["PII_HASH_KEY"]) == 64
    assert first["PII_HASH_KEY"] not in capsys.readouterr().out          # the key is never printed

    main(str(tmp_path))                                                   # running again changes nothing
    assert parse(tmp_path / ".env") == first

    (tmp_path / ".env").write_text("PII_HASH_KEY=my-own-existing-value-kept-as-it-is-0123\n")
    main(str(tmp_path))
    kept = parse(tmp_path / ".env")
    assert kept["PII_HASH_KEY"] == "my-own-existing-value-kept-as-it-is-0123" and kept["ACCOUNTS_DEMO"] == "1"
