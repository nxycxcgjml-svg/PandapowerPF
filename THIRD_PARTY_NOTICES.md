# Third-Party Notices

PFBench is distributed under the MIT License (see [LICENSE](LICENSE)).
The following direct runtime dependencies are distributed under their own
licenses. Always consult the license file shipped with the installed version
for the authoritative terms.

| Package | Primary license | Project |
|---|---|---|
| pandapower | BSD-3-Clause | <https://www.pandapower.org/> |
| streamlit | Apache-2.0 | <https://streamlit.io/> |
| pandas | BSD-3-Clause | <https://pandas.pydata.org/> |
| numpy | BSD-3-Clause | <https://numpy.org/> |
| scipy | BSD-3-Clause | <https://scipy.org/> |
| cvxpy | Apache-2.0 | <https://www.cvxpy.org/> |
| cryptography | Apache-2.0 OR BSD-3-Clause | <https://cryptography.io/> |
| PyYAML | MIT | <https://pyyaml.org/> |
| matplotlib | Matplotlib License (PSF/BSD compatible) | <https://matplotlib.org/> |
| networkx | BSD-3-Clause | <https://networkx.org/> |
| openpyxl | MIT | <https://openpyxl.readthedocs.io/> |

The solver packages installed transitively by cvxpy (Clarabel, OSQP, SCS and
their dependencies) and the transitive dependencies of pandapower and
Streamlit retain their respective licenses. Run `pip show <package>` or inspect
the distribution metadata for exact license contents.

This file is provided for attribution convenience and is not legal advice.
