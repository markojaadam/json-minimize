# Changelog

This project follows [Semantic Versioning](https://semver.org). Before 1.0, minor releases may break the API.

## 0.1.2 - 2026-12-24

- Package metadata: added links to the repository, issues and changelog. No code changes.

## 0.1.1 - 2026-12-22

- Fix quadratic running time on lists with long runs of equal elements: identical
  candidates were each serialized before being found in the cache, which `max_attempts`
  does not limit. Results and predicate calls are unchanged.

## 0.1.0 - 2026-12-22

- Initial release: `minimize`, `MinimizeResult`, `LimitExceeded`.
