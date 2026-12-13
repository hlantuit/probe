"""Internal identifiers (see ID_POLICY.md).

Format:  <kind>:<12 Crockford-base32 chars>   e.g. smp:7K3MQ9X2ZB4F
  kind in site, sf, int, smp, agg, msr, pos, occ, src, asr, ...

Two minting modes:
  * mint()            - random (production): minted once, stored, never recomputed.
  * stable(kind, key) - deterministic UUIDv5 of a natural key; used ONLY by the
                        example builders so the examples are reproducible. A
                        stable() ID is still treated as opaque once loaded.
The ID never encodes meaning that can change (depth, ice type, site name).
"""
import uuid

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_NS = uuid.UUID("6f0d3a52-9b1e-5c55-8a2b-1c4c0f7a9e01")  # PSDB namespace (arbitrary, fixed)


def _b32(n, length=12):
    out = []
    for _ in range(length):
        out.append(_CROCKFORD[n & 31])
        n >>= 5
    return "".join(reversed(out))


def mint(kind):
    return f"{kind}:{_b32(uuid.uuid4().int)}"


def stable(kind, *key_parts):
    key = "|".join(str(k) for k in key_parts)
    return f"{kind}:{_b32(uuid.uuid5(_NS, kind + '|' + key).int)}"
