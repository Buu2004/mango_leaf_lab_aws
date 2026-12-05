"""Prepare local deployment artifacts; makes no AWS calls."""
import argparse
import json
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def outputs(path):
    return {item["OutputKey"]: item["OutputValue"]
            for item in json.loads(path.read_text())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["archive", "website"])
    parser.add_argument("--local", action="store_true",
                        help="Generate website config for http://localhost:8000 without hosting outputs")
    args = parser.parse_args()
    if args.local and args.action != "website":
        parser.error("--local only applies to website")
    destination = ROOT / "lab-private"
    destination.mkdir(exist_ok=True)
    if args.action == "archive":
        archive = destination / "worker-source.zip"
        files = [ROOT / "buildspec.yml", ROOT / "ml/model.py"]
        files += sorted((ROOT / "backend/worker").glob("*.py"))
        files += [ROOT / "backend/worker/Dockerfile",
                  ROOT / "backend/worker/requirements.txt"]
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as target:
            for file in files:
                target.write(file, file.relative_to(ROOT))
        print(archive)
        return

    main_outputs = outputs(destination / "main-outputs.json")
    site_url = ("http://localhost:8000" if args.local
                else outputs(destination / "hosting-outputs.json")["SiteURL"])
    site = destination / "website"
    # This generated directory is disposable; source website/ stays untouched.
    if site.exists():
        shutil.rmtree(site)
    shutil.copytree(ROOT / "website", site)
    config = {
        "apiBaseUrl": main_outputs["ApiBaseUrl"],
        "cognitoDomain": main_outputs["CognitoHostedUiBaseUrl"],
        "cognitoClientId": main_outputs["CognitoClientId"],
        "callbackPath": "/callback/index.html",
        "scope": "openid email profile",
        "maxFileBytes": 5 * 1024 * 1024,
    }
    (site / "config.js").write_text(
        "window.MANGO_CONFIG = " + json.dumps(config, indent=2) + ";\n"
    )
    print(f"Frontend: {site}\nSite: {site_url}")


if __name__ == "__main__":
    main()
