import json, re, sys
src = open(sys.argv[1]).read()
cells = re.split(r"^# %%(.*)$", src, flags=re.M)
nb_cells = []
pre = cells[0].strip()
it = iter(cells[1:])
for marker, body in zip(it, it):
    body = body.strip("\n")
    if "[markdown]" in marker:
        text = "\n".join(l[2:] if l.startswith("# ") else l.lstrip("#") for l in body.splitlines())
        nb_cells.append({"cell_type": "markdown", "id": f"c{len(nb_cells):02d}", "metadata": {}, "source": text.splitlines(True)})
    else:
        nb_cells.append({"cell_type": "code", "id": f"c{len(nb_cells):02d}", "metadata": {}, "execution_count": None, "outputs": [], "source": body.splitlines(True)})
nb = {"cells": nb_cells, "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
      "language_info": {"name": "python"}}, "nbformat": 4, "nbformat_minor": 5}
json.dump(nb, open(sys.argv[2], "w"), indent=1, ensure_ascii=False)
print(len(nb_cells), "cells")
