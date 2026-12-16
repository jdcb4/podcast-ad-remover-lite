# Developing Lite

Use the private Lite repository and branch from dev. Keep the original application independent. Use a full Git checkout to access the 2.1.1 rehearsal baseline. See [verification](Documentation/VERIFICATION.md).

Keep package.json and package-lock.json aligned. Record release changes in [the changelog](Documentation/CHANGELOG.md). Build candidates from clean dev commits with npm run docker:dev. Only publish or promote on explicit approval. Reserve main for approved releases of the exact verified image. Lite uses jdcb4/podcast-ad-remover-lite exclusively. Do not publish private code to a public image registry without permission.
