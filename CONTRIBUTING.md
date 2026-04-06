# Contributing

When contributing to this repository, please first discuss the change you wish to make via issue,
email, or any other method with the owners of this repository before making a change. 

Please note we have a [code of conduct](CODE_OF_CONDUCT.md), please follow it in all your interactions with the project.

# Good Practices

1. Ensure any secret like environment variables or passwords are not pushed to the repository.
2. Update the README.md with details of changes to the interface, this includes new environment 
   variables, exposed ports, useful file locations and container parameters.
3. Increase the version numbers in the `pyproject.toml` and the README.md to the new version.
4. Ensure you use the provided `dev-tools` to format and lint your code.
5. Run frontend checks before opening a PR: `npm run lint`, `npm run test:ci`, and `npm run build` from `frontend/`.
6. Keep API routes thin: orchestration belongs in `src/services/`, and persistence access belongs in `src/repositories/`.
7. Prefer typed request/response models for API boundaries and explicit type annotations for public functions.
8. Ensure any install or build dependencies are removed when pushing to a branch.
9. You may merge pull requests in once you have the sign-off of, at least, a required reviewer and CI checks pass.