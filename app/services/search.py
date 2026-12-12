import http

from bs4 import BeautifulSoup, Tag

from app import constants, schemas, utils
from app.core.connections import get_http_client
from app.exceptions import ScrapingError


async def get_data(search_category: constants.SearchCategory, search_term: str) -> list[schemas.SearchResult]:
    """
    Function to return data based on a user specified search term

    :param search_category: The category the user wants to search for
    :param search_term: The search term
    :return: The parsed data
    """

    async with get_http_client() as client:
        response = await client.get(constants.SEARCH_URL.format(search_term, search_category))
        if response.status_code != http.HTTPStatus.OK:
            raise ScrapingError(url=str(response.url), upstream_status=response.status_code)

    soup = BeautifulSoup(response.content, "lxml")
    return [parse_result(result) for result in soup.find_all("a", class_="sr-row")]


SEARCH_CATEGORIES = {
    "t": constants.SearchCategory.TEAM,
    "p": constants.SearchCategory.PLAYER,
    "e": constants.SearchCategory.EVENT,
    "g": constants.SearchCategory.SERIES,
}


def parse_result(result_data: Tag) -> schemas.SearchResult:
    """
    Function to parse the search result data

    :param result_data: A search row from VLR search page
    :return: The data parsed
    """
    # data-acp is the type letter and id, e.g. t2; series links can be bare slugs such as /vct.
    acp = utils.attr(result_data, "data-acp")
    if not (category := SEARCH_CATEGORIES.get(acp[0])):
        raise ScrapingError(f"Unknown search result category: {acp}", url=utils.attr(result_data, "href"))

    if description := result_data.find("span", class_="sr-sub"):
        description = utils.clean_string(description.text.strip())

    return schemas.SearchResult.model_validate(
        {
            "id": acp[1:],
            "img": utils.get_image_url(utils.as_tag(result_data.find("img"))["src"]),
            "name": utils.clean_string(utils.as_tag(result_data.find("span", class_="sr-name")).text.strip()),
            "category": category,
            "description": description,
        }
    )
