# Developing Lite

Branch from dev in this repository. The original application is retired. No second checkout is required. Use a full Git checkout to access the 2.1.1 rehearsal baseline. GitHub Actions is disabled. Run `npm run verify:full` locally before merging and include the results and any platform skips in your review. See [verification](Documentation/VERIFICATION.md).

Keep package.json and package-lock.json aligned. Record release changes in [the changelog](Documentation/CHANGELOG.md). Build candidates from clean dev commits with npm run docker:dev. Only publish or promote on explicit approval. Reserve main for approved releases of the exact verified image. Lite uses jdcb4/podcast-ad-remover-lite exclusively. Do not publish private code to a public image registry without permission.

Follow [the Lite quality policy](QUALITY.md). Run `npm run quality` before the full verification suite. Use `npm run quality:prune` to remove resolved entries. Check the resulting diff. Keep the ledger empty. Never copy the old fingerprint onto a new finding. See [the migration evidence](Documentation/QUALITY_MIGRATION.md).
