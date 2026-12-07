class DsaiOs < Formula
  desc "Local-first encrypted personal data vault with auditable egress controls"
  homepage "https://github.com/jiubianjushi/DSAI-OS"
  version "1.0.0"
  license "MIT"

  on_macos do
    depends_on arch: :arm64
    url "https://github.com/jiubianjushi/DSAI-OS/releases/download/v1.0.0/dsai-macos-arm64"
    sha256 "TO_BE_FILLED_FROM_V1_0_0_RELEASE_ASSET_DIGEST"
  end

  on_linux do
    depends_on arch: :x86_64
    url "https://github.com/jiubianjushi/DSAI-OS/releases/download/v1.0.0/dsai-linux-x64"
    sha256 "TO_BE_FILLED_FROM_V1_0_0_RELEASE_ASSET_DIGEST"
  end

  def install
    binary = OS.mac? ? "dsai-macos-arm64" : "dsai-linux-x64"
    bin.install binary => "dsai"
  end

  test do
    assert_match "DSAI-OS v1.0.0", shell_output("#{bin}/dsai --version")
  end
end
