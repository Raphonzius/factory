"""Fica no lugar do `javac` durante a compilação: acrescenta o plugin do scip-java e chama o `javac` de verdade.

O scip-java faz isso com scripts bash, que não rodam no Windows. Os valores vêm do ambiente que o factory.py monta.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def main(args):
    env = os.environ
    java, javac = (str(Path(env["JAVA_HOME"], "bin", name)) for name in ("java", "javac"))
    handle, options = tempfile.mkstemp(dir=env["FACTORY_SCIP_TMP"], prefix="javac-")
    os.close(handle)
    plugin, target = env["FACTORY_SCIP_PLUGIN"], env["FACTORY_SCIP_TARGET"]
    # o scip-java lê o javacopts.txt para saber de que biblioteca vem cada classe
    code = subprocess.call([java, f"-Dscip.pluginpath={plugin}", f"-Dscip.sourceroot={env['FACTORY_SCIP_SOURCE']}",
                            f"-Dscip.targetroot={target}", f"-Dscip.output={options}",
                            f"-Dscip.old-output={target}/javacopts.txt",
                            "-classpath", plugin, "org.scip_code.scip_java.javac.InjectScipOptions", *args])
    return code or subprocess.call([javac, *(f"-J{o}" for o in env["FACTORY_SCIP_JVM"].split()), f"@{options}",
                                    *(a for a in args if a.startswith("-J"))])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
