Installation
============

Quick Start
-----------

To install, this repository can be installed by running the following command in 
the python environment of choice.

.. code-block:: bash

   pip install folioflex

Or could be done using GitHub.
   
.. code-block:: bash

   pip install git+https://github.com/jkoestner/folioflex.git

If wanting to do more and develop on the code, the following command can 
be run to install the packages in the requirements.txt file.
   
.. code-block:: bash
   
   pip install -e .

Configuration
-------------

Basic
~~~~~

There are a number of credentials that are used in the ``configs\config.yml`` file.

- **credentials**

  - ``username_passwords``: A mapping of usernames to passwords for the private pages
    (budget, portfolio, and plaid). The private pages are locked when not set.

- **dashboard**

  - ``secret_key``: The key that signs the login cookies, keep it private. Generate one with
    ``python -c "import secrets; print(secrets.token_hex(32))"``. When not set, a random
    key is used and restarting the dashboard logs everyone out.
  - ``debug``: Use the debugger when running locally with
    ``python -m folioflex.dashboard.app``. Defaults to False.
  - ``cookie_secure``: Only send cookies over https. Defaults to True, set to False if
    running locally over http and the login does not stick.
  - ``session_hours``: The hours until a login expires. Defaults to 12.
  - ``proxy_hops``: The number of reverse proxies in front of the dashboard whose
    ``X-Forwarded`` headers can be trusted. Defaults to 0. Set it when behind a proxy,
    since logins are locked for 15 minutes after 3 failures from an address and all
    visitors otherwise share the address of the proxy.

- **api**
  
  - ``fred_api``: The API key for the FRED API
  
- **other**

  - ``redis_url``: The URL for the Redis database
  - ``local_redis``: The URL for the local Redis database
  - ``smtp_username``: The username for the SMTP server
  - ``smtp_password``: The password for the SMTP server
  - ``smtp_server``: The SMTP server
  - ``smtp_port``: The SMTP port

Portfolio
~~~~~~~~~

There are also a number of portfolio specific configurations that are used in the
performance located in the ``configs\portfolio_demo.yml`` file.

  - ``roth``: Whether the portfolio is a roth account. Roth accounts are left out of the
    tax report. Defaults to False.





