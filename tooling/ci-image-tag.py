#!/usr/bin/env python3
"""Deterministic content-addressed tags for Nix-built GHCR CI images."""
import base64
import hashlib
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]

INPUTS = {
    'web': (
        'flake.nix',
        'flake.lock',
        'infra/containers/ci-images.nix',
        'infra/packages/sites.nix',
        'infra/packages/ui-gallery.nix',
    ),
    'rust': (
        'flake.nix',
        'flake.lock',
        'infra/containers/ci-images.nix',
        'infra/packages/librusty-v8.nix',
        'services/catalyst/rust-toolchain.toml',
        'services/catalyst/Cargo.lock',
    ),
    'bevy': (
        'flake.nix',
        'flake.lock',
        'infra/containers/ci-images.nix',
        'infra/packages/bevy-explorer-native.nix',
        'infra/packages/librusty-v8.nix',
        'services/catalyst/rust-toolchain.toml',
        'rendering/bevy-explorer/source/Cargo.lock',
    ),
}


def tag_for(role: str, root: Path = ROOT) -> str:
    if role not in INPUTS:
        raise SystemExit(f'unknown CI image role: {role!r} (expected one of {", ".join(INPUTS)})')
    hasher = hashlib.sha256()
    for rel in INPUTS[role]:
        path = root / rel
        if not path.is_file():
            raise SystemExit(f'missing CI image input: {rel}')
        hasher.update(rel.encode('utf-8') + b'\0')
        if rel == 'rendering/bevy-explorer/source/Cargo.lock':
            # Only the v8 and cef-dll-sys pins in Cargo.lock feed bevy-explorer-native.nix.
            import tomllib
            lock = tomllib.loads(path.read_text(encoding='utf-8'))
            pins = sorted(
                f"{p['name']}={p['version']}"
                for p in lock.get('package', [])
                if p.get('name') in ('v8', 'cef-dll-sys')
            )
            hasher.update('\n'.join(pins).encode('utf-8') + b'\0')
        else:
            hasher.update(path.read_bytes() + b'\0')
    return hasher.hexdigest()[:12]


def image_ref(role: str, owner: str | None = None, root: Path = ROOT) -> str:
    owner = (owner or os.environ.get('GITHUB_REPOSITORY_OWNER') or 'decentraland').lower()
    return f'ghcr.io/{owner}/dcl-one-ci-{role}:{tag_for(role, root)}'


def manifest_exists(owner: str, repo: str, tag: str, token: str | None = None) -> bool:
    """Check whether ghcr.io/<owner>/<repo>:<tag> exists via the OCI Distribution API."""
    scope = f'repository:{owner}/{repo}:pull'
    tok_req = urllib.request.Request(f'https://ghcr.io/token?service=ghcr.io&scope={scope}')
    if token:
        basic = base64.b64encode(f'token:{token}'.encode('utf-8')).decode('ascii')
        tok_req.add_header('Authorization', f'Basic {basic}')
    try:
        with urllib.request.urlopen(tok_req, timeout=10) as resp:
            bearer = json.loads(resp.read().decode('utf-8')).get('token')
        if not bearer:
            return False
        head = urllib.request.Request(
            f'https://ghcr.io/v2/{owner}/{repo}/manifests/{tag}',
            method='HEAD',
            headers={
                'Authorization': f'Bearer {bearer}',
                'Accept': ', '.join([
                    'application/vnd.oci.image.manifest.v1+json',
                    'application/vnd.oci.image.index.v1+json',
                    'application/vnd.docker.distribution.manifest.v2+json',
                    'application/vnd.docker.distribution.manifest.list.v2+json',
                ]),
            },
        )
        with urllib.request.urlopen(head, timeout=10) as resp:
            return 200 <= resp.status < 300
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError):
        return False


def resolve_ref(role: str, owner: str | None = None, token: str | None = None, root: Path = ROOT) -> str:
    owner = (owner or os.environ.get('GITHUB_REPOSITORY_OWNER') or 'decentraland').lower()
    tag = tag_for(role, root)
    repo = f'dcl-one-ci-{role}'
    token = token if token is not None else (os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN') or '')
    if manifest_exists(owner, repo, tag, token or None):
        return f'ghcr.io/{owner}/{repo}:{tag}'
    return f'ghcr.io/{owner}/{repo}:latest'


def main() -> None:
    if len(sys.argv) == 2 and sys.argv[1] == 'all':
        for role in INPUTS:
            print(f'{role}={image_ref(role)}')
            print(f'{role}-tag={tag_for(role)}')
        return
    if len(sys.argv) == 3 and sys.argv[1] == 'tag':
        print(tag_for(sys.argv[2]))
        return
    if len(sys.argv) in (3, 4) and sys.argv[1] == 'ref':
        print(image_ref(sys.argv[2], sys.argv[3] if len(sys.argv) == 4 else None))
        return
    if len(sys.argv) >= 3 and sys.argv[1] == 'resolve':
        for role in sys.argv[2:]:
            print(f'{role}={resolve_ref(role)}')
        return
    raise SystemExit('usage: ci-image-tag.py (all | tag <role> | ref <role> [owner] | resolve <role>...)')


if __name__ == '__main__':
    main()
