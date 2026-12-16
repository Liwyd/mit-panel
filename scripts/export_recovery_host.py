#!/usr/bin/env python3
"""Publish a narrow, read-only host configuration export for the panel container."""

import argparse
import fcntl
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import time

DOMAIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}\Z")
ACCOUNT = re.compile(r"^account\s*=\s*([a-fA-F0-9]+)\s*$", re.MULTILINE)
FILES = ("cert.pem", "chain.pem", "fullchain.pem", "privkey.pem")


def copy_file(source: Path, destination: Path, symlink_within: Path | None = None) -> None:
    if source.is_symlink():
        if symlink_within is None:
            raise ValueError(f"Unexpected symbolic link: {source}")
        source = source.resolve(strict=True)
        if not source.is_relative_to(symlink_within.resolve(strict=True)):
            raise ValueError("Unexpected certificate link destination")
    if not source.exists():
        return
    if not stat.S_ISREG(source.stat().st_mode):
        raise ValueError(f"Expected a regular file: {source}")
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    shutil.copyfile(source, destination)
    destination.chmod(0o600)


def collect(output: Path, deploy: Path, domains: list[str], nginx_names: list[str], acme: Path) -> None:
    for name in ("docker-compose.yml", "docker-compose.override.yml"):
        copy_file(deploy / name, output / "panel" / name)
    nginx = Path("/etc/nginx")
    copy_file(nginx / "conf.d/mitpanel-tls.conf", output / "host/nginx/conf.d/mitpanel-tls.conf")
    for name in nginx_names:
        for cert in FILES[2:]:
            directory = Path("ssl") / name
            copy_file(nginx / directory / cert, output / "host/nginx" / directory / cert, nginx / "ssl")
    le = Path("/etc/letsencrypt")
    target = output / "host/letsencrypt"
    for domain in domains:
        renewal = le / "renewal" / f"{domain}.conf"
        copy_file(renewal, target / "renewal" / renewal.name)
        if renewal.is_file():
            account = ACCOUNT.search(renewal.read_text())
            if account:
                for path in (le / "accounts").glob(f"*/directory/{account[1]}/*.json"):
                    copy_file(path, target / path.relative_to(le))
        for filename in FILES:
            live = Path("live") / domain / filename
            copy_file(le / live, target / live, le / "archive")
        for path in (le / "archive" / domain).glob("*.pem"):
            copy_file(path, target / path.relative_to(le))
    hook = Path("renewal-hooks/deploy/dwunli-to-opt.sh")
    if "dwunli.draking.ir" in domains:
        copy_file(le / hook, target / hook)
    if "wunli.draking.ir" in domains:
        copy_file(acme / "account.conf", output / "host/acme/account.conf")
        directory = Path("ca/acme-v02.api.letsencrypt.org/directory")
        for name in ("account.json", "account.key", "ca.conf"):
            copy_file(acme / directory / name, output / "host/acme" / directory / name)
        ec = "wunli.draking.ir_ecc"
        for name in ("wunli.draking.ir.conf", "wunli.draking.ir.cer", "wunli.draking.ir.key", "ca.cer", "fullchain.cer"):
            copy_file(acme / ec / name, output / "host/acme" / ec / name)


def publish(destination: Path, deploy: Path, domains: list[str], nginx_names: list[str], acme: Path) -> None:
    os.umask(0o077)
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (destination / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        staging = Path(tempfile.mkdtemp(prefix="export-", dir=destination))
        pointer = destination / ".current-new"
        try:
            collect(staging, deploy, domains, nginx_names, acme)
            pointer.unlink(missing_ok=True)
            pointer.symlink_to(staging.name)
            os.replace(pointer, destination / "current")
        except BaseException:
            shutil.rmtree(staging)
            raise
        # Keep previous immutable generations long enough for active backups.
        for path in destination.glob("export-*"):
            if path != staging and not path.is_symlink() and path.is_dir() and time.time() - path.stat().st_mtime > 7200:
                shutil.rmtree(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--deployment", type=Path, default=Path("/opt/mit-panel"))
    parser.add_argument("--domain", action="append", default=[])
    parser.add_argument("--nginx-cert-directory", action="append", default=[])
    parser.add_argument("--acme-home", type=Path, default=Path("/root/.acme.sh"))
    args = parser.parse_args()
    for value in args.domain + args.nginx_cert_directory:
        if not DOMAIN.fullmatch(value):
            parser.error("Domain and certificate directory names must be single safe path components")
    publish(args.output, args.deployment, args.domain, args.nginx_cert_directory, args.acme_home)


if __name__ == "__main__":
    main()
