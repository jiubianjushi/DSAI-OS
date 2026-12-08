class DsaiOs < Formula
  desc "Local-first encrypted personal data vault with auditable egress controls"
  homepage "https://github.com/jiubianjushi/DSAI-OS"
  version "1.1.0"
  license "MIT"

  on_macos do
    depends_on arch: :arm64
    url "https://github.com/jiubianjushi/DSAI-OS/releases/download/v1.1.0/dsai-macos-arm64"
    sha256 "2b63fbcd4db08f17829d1f8db804cba9a6dd2bc29e845a7717c51cc99b0b7c24"
  end

  on_linux do
    depends_on arch: :x86_64
    url "https://github.com/jiubianjushi/DSAI-OS/releases/download/v1.1.0/dsai-linux-x64"
    sha256 "7a22a67c8012285041d144acee6f746021f1cede8ba7e14ddd9968d19717d3b1"
  end

  def install
    binary = OS.mac? ? "dsai-macos-arm64" : "dsai-linux-x64"
    bin.install binary => "dsai"
  end

  test do
    assert_match "DSAI-OS v1.1.0", shell_output("#{bin}/dsai --version")
  end
end
