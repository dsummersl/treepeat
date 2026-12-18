# Setup

- Clone the repository from the remote server
- Create a fresh virtual environment for the project
- Install all dependencies using the lock file
- Run the full test suite to verify the setup
- Configure your editor to use the project formatter
- Commit your changes on a feature branch
- Open a pull request and request a review

## Release

- Bump the version number in the package metadata
- Update the changelog with every user facing change
- Tag the release commit with the new version number
- Build the source and wheel distributions locally
- Upload the distributions to the package index
- Announce the release on the project mailing list

## Review

- Read the description to understand the intent of the change
- Check that new behaviour is covered by automated tests
- Run the change locally against a realistic sample project
- Look for duplicated logic that could be shared instead
- Confirm the documentation matches the new behaviour
- Leave clear and actionable comments for the author
