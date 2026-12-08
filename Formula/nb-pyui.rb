class NbPyui < Formula
  desc "Qt (PySide6) user interface for the nb note-taking tool"
  homepage "https://github.com/joemat/nb-pyui"
  url "https://github.com/joemat/nb-pyui/archive/refs/tags/v0.9.0.tar.gz"
  sha256 "c09e75c9245eb926deb976efc2f521bf47d2bda2357e2df50efcd9abf1396540"
  head "https://github.com/joemat/nb-pyui.git", branch: "main"
  license "Apache-2.0"

  depends_on "nb"
  depends_on "pygments"
  depends_on "pyside"
  depends_on "python@3.15"

  def install
    python = Formula["python@3.15"]
    site = libexec/"lib/python3.15/site-packages"
    site.install "nb_pyui"
    pyside_site = Formula["pyside"].opt_prefix/"lib/python3.15/site-packages"
    pygments_site = Formula["pygments"].opt_prefix/"lib/python3.15/site-packages"
    (bin/"nb-pyui").write <<~SH
      #!/bin/bash
      export PYTHONPATH="#{site}:#{pyside_site}:#{pygments_site}${PYTHONPATH:+:$PYTHONPATH}"
      exec "#{python.opt_bin}/python3.15" -m nb_pyui "$@"
    SH
    pkgshare.install "plugin/ui.nb-plugin"
  end

  def caveats
    <<~EOS
      To enable the `nb ui` command, install the plugin once:
        mkdir -p ~/.nb/.plugins
        ln -sf #{opt_pkgshare}/ui.nb-plugin ~/.nb/.plugins/ui.nb-plugin

      Optional diagram rendering needs these tools (install only if you use them):
        brew install plantuml   # PlantUML diagrams
        brew install termaid    # Mermaid diagrams as text
    EOS
  end

  test do
    assert_match "Qt user interface", shell_output("#{bin}/nb-pyui --help")
  end
end
