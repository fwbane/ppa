<!---
Copyright [YEAR] TransPerfect
-->

<h1 align="center">🌐 Project Name </h1> 


<p align="center">
    <a href="LICENSE">
        <img alt="license" src="https://img.shields.io/badge/license-CC_BY_NC_ND_4.0-green">
    </a>
    <a href="CODE_OF_CONDUCT.md">
        <img alt="Contributor Covenant" src="https://img.shields.io/badge/Contributor%20Covenant-v2.0-green">
    </a>
</p>

<h3 align="center">
    <p><b>Brief project description</b></p>
</h3>

# 👋 Introduction

Describe here what is the purpose of this project, what your code solves, potential use cases, etc.

# 🛠️ Installation

Describe how to install this project.

This project uses [uv](https://docs.astral.sh/uv/) for dependency and environment management. Please, [install it](https://docs.astral.sh/uv/getting-started/installation/) before setting up the project as:

```bash
git clone <repository-url>
cd <project_folder>
uv sync
```

You will also need to set up environment variables, especially:

```bash
KEY_1=<KEY_1>
KEY_2=<KEY_2>
...
```

# 🚀 How to run it

Projects can often be used in different ways. This template covers all the common options: Programmatic, CLI, API, and UI. Keep only the sections that apply to your project and remove the rest.

## 👩‍💻 Programmatic Usage
If applies, describe how to use your project programmatically. This scenario is very common when the project is a library that can be reused in different projects, e.g., compute embeddings, train models, etc.

## 📟 CLI Usage
If applies, describe how to use your project through the CLI. This scenario is very common when the project is a tool to run experiments that can be conditioned with arguments, e.g., a tool to run experiments with MT models that allows to change data preprocessing, learning rates, etc. If your application fits in this definition, please, be sure that it provides a `--help` command to describe the arguments and show the output of `--help` in a code block here.

## 🔌 API Usage
If applies, describe how to run and deploy your API. This scenario is very common for products, where we deploy an API that can be reused in other products. If your project contains an API, please specify how to run the API from CLI, how to deploy it with Docker (if applicable) and what endpoints are exposed.

## 🎨 UI Usage
If applies, describe how to run and deploy your UI. Again, this is a very common scenario for final products. If your project contains a UI, please, specify how to run the UI from CLI and how to deploy it with Docker (if applicable).

# 🚧 Limitations
No project is free of limitations, from the data to the code. List and briefly describe them appropriately in this section, e.g.:

- Current explainers are purely based on attention weights, that although fast, couldn't correlate with human judgements.

- Only tsv files are supported.

# 👷 TODOs

Specify here a list of TODOs if there is anything in which you are working or you plan is worthy to continue working to improve the project:

- [ ] Implement gradient-based explainers
- [x] Add support for excel files

# 📖 Citation

If your work ends up in any media like a research paper, blog, video, etc. Add a bibtex citation for your colleagues to cite it appropriately:

```
@misc{super-paper,
      title={Research template: an effort to standardize coding collaboration}, 
      author={José-Ángel González, Ian Borrego, Alan Vivares},
      year={2025},
      eprint={2401.03946},
      archivePrefix={arXiv},
      primaryClass={cs.CL}
}
```

# 🤝 Contribute

Here describe preconditions to contribute to the project, e.g.:

- Install and use the dev-tools for correctly formatting the code when contributing to this repo.

It's always nice to give appropriate credits to your colleagues if you collaborated with them at some point of the project:

| Author | Role | Contributions |
|--------|------|---------------|
| X       | Senior Researcher     |  Conceptualization, ...             |
| Y       | AI Engineer     | Deployment, ...              |
| Z       | Junior Researcher     |  Implementation of ..., ...              |