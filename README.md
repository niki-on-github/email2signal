# email2signal

This project was built to solve my use case of sending K8S alerts via Signal. Most code was adopted from [LeoVerto/email2signal](https://github.com/LeoVerto/email2signal).

Currently this just means that a container running a Python app listens on port 8025 for incoming emails, extracts the
subject and the email text, and finally utilizes another container running signal-cli ([bbernhard/signal-cli-rest-api](https://github.com/bbernhard/signal-cli-rest-api)) to send a message to a signal number set in the receiver address.

For an example usage see my [nixos-k3s](https://github.com/niki-on-github/nixos-k3s) repository.

## Custom Signal text

If an email has the header `X-Signal-Message`, its value is sent to Signal instead of the subject and body. It may use the
[text styles](https://github.com/bbernhard/signal-cli-rest-api) of signal-cli-rest-api (e.g. `**bold**`). This allows a short
notification while the email keeps all details, e.g. with a templated header in the Alertmanager `email_configs`.
