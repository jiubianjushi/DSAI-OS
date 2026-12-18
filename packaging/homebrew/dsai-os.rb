class DsaiOs < Formula
  desc "Local-first encrypted personal data vault with auditable egress controls"
  homepage "https://github.com/jiubianjushi/DSAI-OS"
  version "2.0.0"
  license "MIT"

  on_macos do
    depends_on arch: :arm64
    url "https://github.com/jiubianjushi/DSAI-OS/releases/download/v2.0.0/dsai-macos-arm64"
    sha256 "6d5c9deb7bd4e5a1b27f188974fec179d58277c04bdc04321e46c277d6d08b5b"
  end

  on_linux do
    depends_on arch: :x86_64
    url "https://github.com/jiubianjushi/DSAI-OS/releases/download/v2.0.0/dsai-linux-x64"
    sha256 "756fbe17aa5a2d6d71a99e99213bcc5f1dce5a1f479db8a8cc64cde1c03a983a"
  end

  def install
    binary = OS.mac? ? "dsai-macos-arm64" : "dsai-linux-x64"
    bin.install binary => "dsai"
  end

  test do
    assert_match "DSAI-OS v2.0.0", shell_output("#{bin}/dsai --version")
  end
end
