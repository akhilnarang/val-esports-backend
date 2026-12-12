import http

from bs4 import BeautifulSoup
from pydantic import HttpUrl

from app import constants, schemas, utils
from app.core.connections import get_http_client
from app.exceptions import ScrapingError


async def standings_list(year: int) -> schemas.Standings:
    """
    Function to parse standings from the VLR.gg standings page for a given year

    :param year: The VCT year
    :return: The parsed standings
    """
    async with get_http_client() as client:
        response = await client.get(constants.STANDINGS_URL.format(year))
        if response.status_code != http.HTTPStatus.OK:
            raise ScrapingError(url=str(response.url), upstream_status=response.status_code)

    soup = BeautifulSoup(response.content, "lxml")

    circuits = []
    for group in soup.find_all("div", class_="eg-standing-group"):
        region = utils.as_tag(group.find("div", class_="wf-label")).get_text().strip()
        table = utils.as_tag(group.find("table"))
        teams = []
        rank = 1
        for row in table.find_all("tr")[1:]:  # Skip header
            team_td = row.find("td", class_="eg-standing-group-team")
            if team_td:
                a = utils.as_tag(team_td.find("a"))
                id = int(utils.get_href(a["href"]).split("/")[2])
                logo = HttpUrl(utils.get_image_url(utils.as_tag(a.find("img"))["src"]))
                name_div = utils.as_tag(a.find("div", class_="text-of"))
                name = utils.as_tag(name_div.find("div", recursive=False)).get_text().strip()
                country = name_div.find_all("div")[1].get_text().strip()
                points_td = row.find_all("td")[1]
                points = int(points_td.get_text().strip().split()[0])
                teams.append(
                    schemas.TeamStanding(name=name, id=id, logo=logo, rank=rank, points=points, country=country)
                )
                rank += 1
        circuits.append(schemas.CircuitStanding(region=region, teams=teams))

    return schemas.Standings(year=year, circuits=circuits)
